from __future__ import annotations

import unittest
from typing import Any
from unittest.mock import patch

from bson import ObjectId

from backend.repositorios.facturas_mongodb import (
    ESTADO_PENDIENTE,
    FacturaDuplicadaError,
    _normalizar_identidad_dte,
    guardar_factura,
)


class FakeCollection:
    def __init__(self) -> None:
        self.documents: list[dict[str, Any]] = []

    def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        for document in self.documents:
            if any(document.get(field) != value for field, value in query.items() if field != "_id"):
                continue
            excluded_id = query.get("_id", {}).get("$ne")
            if excluded_id is not None and document["_id"] == excluded_id:
                continue
            return document
        return None

    def insert_one(self, document: dict[str, Any]) -> None:
        document["_id"] = ObjectId()
        self.documents.append(document)


class FakeGridFS:
    def __init__(self) -> None:
        self.file_ids: set[ObjectId] = set()

    def upload_from_stream(
        self,
        filename: str,
        content: bytes,
        metadata: dict[str, str],
    ) -> ObjectId:
        file_id = ObjectId()
        self.file_ids.add(file_id)
        return file_id

    def delete(self, file_id: ObjectId) -> None:
        self.file_ids.discard(file_id)


class InvoiceDeduplicationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.collection = FakeCollection()
        self.files = FakeGridFS()
        self.resources = patch(
            "backend.repositorios.facturas_mongodb._recursos",
            return_value=(self.collection, self.files),
        )
        self.resources.start()
        self.addCleanup(self.resources.stop)

    def test_normalizes_supplier_rut_and_folio_for_dte_key(self) -> None:
        identity = _normalizar_identidad_dte(
            {
                "rut_emisor": "76.123.456-0",
                "tipo_dte": "033",
                "folio": "000123",
            }
        )

        self.assertEqual(identity["dte_key"], "761234560:33:123")

    def test_rejects_partially_entered_dte_identity(self) -> None:
        with self.assertRaisesRegex(ValueError, "Completa el RUT"):
            _normalizar_identidad_dte(
                {
                    "rut_emisor": "76.123.456-0",
                    "tipo_dte": "",
                    "folio": "123",
                }
            )

    def test_rejects_invalid_supplier_check_digit(self) -> None:
        with self.assertRaisesRegex(ValueError, "dígito verificador"):
            _normalizar_identidad_dte(
                {
                    "rut_emisor": "76.123.456-7",
                    "tipo_dte": "33",
                    "folio": "123",
                }
            )

    def test_blocks_reupload_of_same_file(self) -> None:
        content = b"invoice-content"
        self._save(content)

        with self.assertRaisesRegex(FacturaDuplicadaError, "Factura duplicada"):
            self._save(content)

        self.assertEqual(len(self.collection.documents), 1)
        self.assertEqual(len(self.files.file_ids), 1)

    def test_blocks_different_file_with_same_dte_identity(self) -> None:
        identity = {
            "rut_emisor": "76.123.456-0",
            "tipo_dte": "33",
            "folio": "123",
        }
        self._save(b"first-file", identity)

        with self.assertRaisesRegex(FacturaDuplicadaError, "Factura duplicada"):
            self._save(b"second-file", identity)

        self.assertEqual(len(self.collection.documents), 1)
        self.assertEqual(len(self.files.file_ids), 1)

    def _save(
        self,
        content: bytes,
        identity: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return guardar_factura(
            content,
            "factura.xml",
            "application/xml",
            1,
            [],
            "XML_DTE",
            identidad_dte=identity,
        )


if __name__ == "__main__":
    unittest.main()
