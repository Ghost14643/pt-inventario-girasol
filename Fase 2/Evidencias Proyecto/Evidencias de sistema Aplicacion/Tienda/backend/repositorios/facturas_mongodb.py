from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

from bson import ObjectId
from gridfs import GridFSBucket
from gridfs.errors import NoFile
from pymongo import MongoClient, ReturnDocument
from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError, PyMongoError

from backend.logica.factura_ocr import extraer_identidad_dte_xml

ESTADO_PENDIENTE = "PENDIENTE_APROBACION"
ESTADO_PROCESANDO = "EN_PROCESO_APROBACION"
ESTADO_APROBADA = "APROBADA"
ESTADO_ELIMINANDO = "ELIMINANDO"

_logger = logging.getLogger(__name__)
_client: MongoClient[dict[str, Any]] | None = None
_facturas: Collection[dict[str, Any]] | None = None
_archivos: GridFSBucket | None = None
_resource_lock = Lock()


class FacturaDuplicadaError(Exception):
    pass


def _digito_verificador(rut: str) -> str:
    total = 0
    factor = 2
    for digit in reversed(rut[:-1]):
        total += int(digit) * factor
        factor = 2 if factor == 7 else factor + 1
    check = 11 - total % 11
    return "0" if check == 11 else "K" if check == 10 else str(check)


def _normalizar_identidad_dte(
    identidad: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if identidad is None:
        return None

    rut = re.sub(r"[.\-\s]", "", str(identidad.get("rut_emisor") or "")).upper()
    tipo = str(identidad.get("tipo_dte") or "").strip()
    folio = str(identidad.get("folio") or "").strip()
    values = (rut, tipo, folio)
    if not any(values):
        return None
    if not all(values):
        raise ValueError("Completa el RUT emisor, tipo DTE y folio de la factura")
    if not re.fullmatch(r"\d{1,8}[0-9K]", rut):
        raise ValueError("El RUT emisor de la factura no es válido")
    if _digito_verificador(rut) != rut[-1]:
        raise ValueError("El dígito verificador del RUT emisor no es válido")
    if not re.fullmatch(r"\d{1,3}", tipo) or int(tipo) <= 0:
        raise ValueError("El tipo DTE debe ser un número positivo")
    if not re.fullmatch(r"\d{1,20}", folio) or int(folio) <= 0:
        raise ValueError("El folio debe ser un número positivo")
    normalized_type = str(int(tipo))
    normalized_folio = str(int(folio))
    return {
        "rut_emisor": rut,
        "tipo_dte": int(normalized_type),
        "folio": normalized_folio,
        "dte_key": f"{rut}:{normalized_type}:{normalized_folio}",
    }


def _buscar_duplicado(
    facturas: Collection[dict[str, Any]],
    *,
    file_sha256: str | None = None,
    dte_key: str | None = None,
    excluir_id: ObjectId | None = None,
) -> dict[str, Any] | None:
    for field, value in (("file_sha256", file_sha256), ("dte_key", dte_key)):
        if not value:
            continue
        query: dict[str, Any] = {field: value}
        if excluir_id is not None:
            query["_id"] = {"$ne": excluir_id}
        document = facturas.find_one(query)
        if document is not None:
            return document
    return None


def _mensaje_duplicado(documento: dict[str, Any]) -> str:
    nombre = documento.get("nombre_archivo") or "una factura registrada"
    return f"Factura duplicada: ya existe {nombre} con estado {documento.get('estado', 'desconocido')}"


def _recursos() -> tuple[Collection[dict[str, Any]], GridFSBucket]:
    global _client, _facturas, _archivos
    with _resource_lock:
        if _client is None:
            client: MongoClient[dict[str, Any]] = MongoClient(
                os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017"),
                serverSelectionTimeoutMS=5000,
                tz_aware=True,
            )
            try:
                client.admin.command("ping")
                database = client[os.getenv("MONGO_DATABASE", "girasol")]
                collection = database["facturas"]
                collection.create_index([("estado", 1), ("fecha_creacion", -1)])
                collection.create_index(
                    "file_sha256",
                    unique=True,
                    partialFilterExpression={
                        "dedupe_version": 1,
                        "file_sha256": {"$type": "string"},
                    },
                    name="uq_facturas_file_sha256",
                )
                collection.create_index(
                    "dte_key",
                    unique=True,
                    partialFilterExpression={
                        "dedupe_version": 1,
                        "dte_key": {"$type": "string"},
                    },
                    name="uq_facturas_dte_key",
                )
            except PyMongoError:
                client.close()
                raise
            _client = client
            _facturas = collection
            _archivos = GridFSBucket(database, bucket_name="facturas_archivos")

    assert _facturas is not None and _archivos is not None
    return _facturas, _archivos


def _object_id(factura_id: str) -> ObjectId | None:
    return ObjectId(factura_id) if ObjectId.is_valid(factura_id) else None


def _publicar(documento: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(documento["_id"]),
        "nombre_archivo": documento["nombre_archivo"],
        "content_type": documento["content_type"],
        "estado": documento["estado"],
        "estado_ocr": documento["estado_ocr"],
        "items": documento["items"],
        "rut_emisor": documento.get("rut_emisor"),
        "tipo_dte": documento.get("tipo_dte"),
        "folio": documento.get("folio"),
        "fecha_creacion": documento["fecha_creacion"].isoformat(),
        "fecha_actualizacion": documento["fecha_actualizacion"].isoformat(),
        "aprobada_por": documento.get("aprobada_por"),
        "fecha_aprobacion": (
            documento["fecha_aprobacion"].isoformat()
            if documento.get("fecha_aprobacion")
            else None
        ),
    }


def guardar_factura(
    contenido: bytes,
    nombre_archivo: str,
    content_type: str,
    id_usuario: int,
    items: list[dict[str, Any]],
    extraction_method: str,
    identidad_dte: dict[str, Any] | None = None,
) -> dict[str, Any]:
    facturas, archivos = _recursos()
    normalized_identity = _normalizar_identidad_dte(identidad_dte)
    file_sha256 = hashlib.sha256(contenido).hexdigest()
    duplicate = _buscar_duplicado(
        facturas,
        file_sha256=file_sha256,
        dte_key=normalized_identity["dte_key"] if normalized_identity else None,
    )
    if duplicate is not None:
        raise FacturaDuplicadaError(_mensaje_duplicado(duplicate))

    ahora = datetime.now(timezone.utc)
    archivo_id = archivos.upload_from_stream(
        nombre_archivo,
        contenido,
        metadata={"content_type": content_type},
    )
    documento = {
        "nombre_archivo": nombre_archivo,
        "content_type": content_type,
        "archivo_id": archivo_id,
        "estado": ESTADO_PENDIENTE,
        "estado_ocr": extraction_method,
        "items": items,
        "file_sha256": file_sha256,
        "dedupe_version": 1,
        "creada_por": id_usuario,
        "fecha_creacion": ahora,
        "fecha_actualizacion": ahora,
    }
    if normalized_identity is not None:
        documento.update(normalized_identity)
    try:
        facturas.insert_one(documento)
    except DuplicateKeyError as exc:
        try:
            archivos.delete(archivo_id)
        except PyMongoError:
            _logger.exception("No se pudo eliminar un archivo duplicado huérfano")
        duplicate = _buscar_duplicado(
            facturas,
            file_sha256=file_sha256,
            dte_key=normalized_identity["dte_key"] if normalized_identity else None,
        )
        raise FacturaDuplicadaError(
            _mensaje_duplicado(duplicate or {})
        ) from exc
    except Exception:
        try:
            archivos.delete(archivo_id)
        except PyMongoError:
            _logger.exception("No se pudo eliminar un archivo de factura huérfano")
        raise
    return _publicar(documento)


def reindexar_facturas_existentes() -> dict[str, int]:
    facturas, archivos = _recursos()
    cursor = facturas.find({"dedupe_version": {"$ne": 1}})
    indexadas = 0
    archivos_faltantes = 0
    duplicadas = 0
    for documento in cursor:
        archivo = None
        try:
            archivo = archivos.open_download_stream(documento["archivo_id"])
            contenido = archivo.read()
        except NoFile:
            archivos_faltantes += 1
            _logger.warning(
                "No se pudo reindexar la factura %s: falta el archivo de GridFS",
                documento["_id"],
            )
            continue
        finally:
            if archivo is not None:
                archivo.close()

        updates: dict[str, Any] = {}
        if not documento.get("file_sha256"):
            updates["file_sha256"] = hashlib.sha256(contenido).hexdigest()
        if (
            not documento.get("dte_key")
            and Path(documento.get("nombre_archivo", "")).suffix.lower() == ".xml"
        ):
            identity = _normalizar_identidad_dte(
                extraer_identidad_dte_xml(contenido)
            )
            if identity is not None:
                updates.update(identity)
        file_sha256 = updates.get("file_sha256", documento.get("file_sha256"))
        dte_key = updates.get("dte_key", documento.get("dte_key"))
        duplicate = _buscar_duplicado(
            facturas,
            file_sha256=file_sha256,
            dte_key=dte_key,
            excluir_id=documento["_id"],
        )
        if duplicate is not None:
            duplicadas += 1
            _logger.warning(
                "La factura %s comparte identificadores con la factura %s",
                documento["_id"],
                duplicate["_id"],
            )
        elif file_sha256 or dte_key:
            updates["dedupe_version"] = 1
        if updates:
            facturas.update_one(
                {"_id": documento["_id"]},
                {"$set": updates},
            )
            indexadas += 1
    return {
        "indexadas": indexadas,
        "archivos_faltantes": archivos_faltantes,
        "duplicadas": duplicadas,
    }


def listar_pendientes() -> list[dict[str, Any]]:
    facturas, _ = _recursos()
    documentos = facturas.find(
        {"estado": {"$in": [ESTADO_PENDIENTE, ESTADO_PROCESANDO]}}
    ).sort("fecha_creacion", -1).limit(200)
    return [_publicar(documento) for documento in documentos]


def listar_aprobadas_con_items() -> list[dict[str, Any]]:
    facturas, _ = _recursos()
    documentos = facturas.find(
        {"estado": ESTADO_APROBADA},
        {"items": 1},
    ).sort([("fecha_aprobacion", -1), ("_id", -1)])
    return [
        {"id": str(documento["_id"]), "items": documento.get("items", [])}
        for documento in documentos
    ]


def obtener_factura(factura_id: str) -> dict[str, Any] | None:
    object_id = _object_id(factura_id)
    if object_id is None:
        return None
    facturas, _ = _recursos()
    documento = facturas.find_one({"_id": object_id})
    return _publicar(documento) if documento else None


def eliminar_factura_pendiente(factura_id: str) -> bool:
    object_id = _object_id(factura_id)
    if object_id is None:
        return False

    facturas, archivos = _recursos()
    documento = facturas.find_one_and_update(
        {"_id": object_id, "estado": ESTADO_PENDIENTE},
        {"$set": {"estado": ESTADO_ELIMINANDO}},
        return_document=ReturnDocument.AFTER,
    )
    es_reintento = documento is None
    if es_reintento:
        documento = facturas.find_one(
            {"_id": object_id, "estado": ESTADO_ELIMINANDO}
        )
    if documento is None:
        return False

    try:
        archivos.delete(documento["archivo_id"])
    except NoFile:
        pass
    except PyMongoError:
        if not es_reintento:
            try:
                facturas.update_one(
                    {"_id": object_id, "estado": ESTADO_ELIMINANDO},
                    {"$set": {"estado": ESTADO_PENDIENTE}},
                )
            except PyMongoError:
                _logger.exception("No se pudo restaurar la factura pendiente")
        raise

    resultado = facturas.delete_one(
        {"_id": object_id, "estado": ESTADO_ELIMINANDO}
    )
    if resultado.deleted_count != 1:
        raise RuntimeError("No se pudo eliminar el registro de la factura")
    return True


def obtener_archivo(factura_id: str) -> tuple[bytes, str, str] | None:
    object_id = _object_id(factura_id)
    if object_id is None:
        return None
    facturas, archivos = _recursos()
    documento = facturas.find_one({"_id": object_id})
    if documento is None:
        return None
    archivo = archivos.open_download_stream(documento["archivo_id"])
    try:
        contenido = archivo.read()
    finally:
        archivo.close()
    return contenido, documento["content_type"], documento["nombre_archivo"]


def actualizar_items(
    factura_id: str,
    items: list[dict[str, Any]],
    identidad_dte: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    object_id = _object_id(factura_id)
    if object_id is None:
        return None
    facturas, _ = _recursos()
    normalized_identity = _normalizar_identidad_dte(identidad_dte)
    duplicate = _buscar_duplicado(
        facturas,
        dte_key=normalized_identity["dte_key"] if normalized_identity else None,
        excluir_id=object_id,
    )
    if duplicate is not None:
        raise FacturaDuplicadaError(_mensaje_duplicado(duplicate))

    fields = {
        "items": items,
        "fecha_actualizacion": datetime.now(timezone.utc),
        "rut_emisor": normalized_identity["rut_emisor"] if normalized_identity else None,
        "tipo_dte": normalized_identity["tipo_dte"] if normalized_identity else None,
        "folio": normalized_identity["folio"] if normalized_identity else None,
    }
    update: dict[str, Any] = {"$set": fields}
    if normalized_identity is not None:
        fields["dte_key"] = normalized_identity["dte_key"]
        fields["dedupe_version"] = 1
    else:
        update["$unset"] = {"dte_key": ""}
    try:
        documento = facturas.find_one_and_update(
            {"_id": object_id, "estado": ESTADO_PENDIENTE},
            update,
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError as exc:
        duplicate = _buscar_duplicado(
            facturas,
            dte_key=normalized_identity["dte_key"] if normalized_identity else None,
            excluir_id=object_id,
        )
        raise FacturaDuplicadaError(_mensaje_duplicado(duplicate or {})) from exc
    return _publicar(documento) if documento else None


def reclamar_para_aprobacion(factura_id: str) -> dict[str, Any] | None:
    object_id = _object_id(factura_id)
    if object_id is None:
        return None
    facturas, _ = _recursos()
    documento = facturas.find_one_and_update(
        {
            "_id": object_id,
            "estado": {"$in": [ESTADO_PENDIENTE, ESTADO_PROCESANDO]},
        },
        {
            "$set": {
                "estado": ESTADO_PROCESANDO,
                "fecha_actualizacion": datetime.now(timezone.utc),
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    return _publicar(documento) if documento else None


def devolver_a_pendiente(factura_id: str) -> None:
    object_id = _object_id(factura_id)
    if object_id is None:
        return
    facturas, _ = _recursos()
    facturas.update_one(
        {"_id": object_id, "estado": ESTADO_PROCESANDO},
        {
            "$set": {
                "estado": ESTADO_PENDIENTE,
                "fecha_actualizacion": datetime.now(timezone.utc),
            }
        },
    )


def marcar_aprobada(factura_id: str, id_usuario: int) -> dict[str, Any] | None:
    object_id = _object_id(factura_id)
    if object_id is None:
        return None
    facturas, _ = _recursos()
    ahora = datetime.now(timezone.utc)
    documento = facturas.find_one_and_update(
        {"_id": object_id, "estado": ESTADO_PROCESANDO},
        {
            "$set": {
                "estado": ESTADO_APROBADA,
                "aprobada_por": id_usuario,
                "fecha_aprobacion": ahora,
                "fecha_actualizacion": ahora,
            }
        },
        return_document=ReturnDocument.AFTER,
    )
    if documento is None:
        documento = facturas.find_one({"_id": object_id, "estado": ESTADO_APROBADA})
    return _publicar(documento) if documento else None
