from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from typing import Any
import unicodedata

from mysql.connector import IntegrityError

from backend.db.mariadb import asegurar_esquema_producto, conectar_mariadb


def _variant_sku_base(codigo_base: str, talla: str | None, color: str | None) -> str:
    prefix_source = unicodedata.normalize("NFKD", codigo_base)
    prefix = prefix_source.encode("ascii", "ignore").decode("ascii")
    prefix = re.sub(r"[^A-Za-z0-9]+", "-", prefix).strip("-").upper() or "SKU"
    suffix_parts = []
    if color:
        color_source = unicodedata.normalize("NFKD", color.strip().split()[0])
        color_letters = re.sub(
            r"[^A-Za-z0-9]",
            "",
            color_source.encode("ascii", "ignore").decode("ascii"),
        ).upper()
        suffix_parts.append(color_letters[:2] or "CO")
    if talla:
        size_source = unicodedata.normalize("NFKD", talla.strip())
        size_token = size_source.encode("ascii", "ignore").decode("ascii")
        suffix_parts.append(
            re.sub(r"[^A-Za-z0-9]+", "-", size_token).strip("-").upper()
        )
    if not suffix_parts:
        return prefix[:50]
    suffix = "-".join(suffix_parts)
    available_prefix_length = max(1, 49 - len(suffix))
    return f"{prefix[:available_prefix_length]}-{suffix}"[:50]


def _unique_variant_sku(
    cursor: Any,
    base: str,
    reserved: set[str],
) -> str:
    candidate = base[:50]
    suffix_number = 1
    while True:
        normalized = candidate.casefold()
        if normalized not in reserved:
            cursor.execute(
                "SELECT id_variante FROM variante_producto WHERE LOWER(TRIM(sku)) = LOWER(%s) LIMIT 1",
                (candidate,),
            )
            variant_exists = cursor.fetchone() is not None
            cursor.execute(
                "SELECT id_producto FROM producto WHERE LOWER(TRIM(codigo_base)) = LOWER(%s) LIMIT 1",
                (candidate,),
            )
            product_exists = cursor.fetchone() is not None
            if not variant_exists and not product_exists:
                reserved.add(normalized)
                return candidate
        suffix_number += 1
        suffix = f"-{suffix_number}"
        candidate = f"{base[:50 - len(suffix)]}{suffix}"


def aplicar_factura_aprobada(
    factura_id: str,
    items: list[dict[str, Any]],
    id_usuario: int,
) -> dict[str, Any]:
    cantidades: dict[str, int] = {}
    precios: dict[str, tuple[Decimal, Decimal | None]] = {}
    datos_producto: dict[str, dict[str, str | None]] = {}
    grupos_producto: dict[str, dict[str, str]] = {}
    orden_skus: list[str] = []
    variantes_procesadas: dict[tuple[str, str, str, str, str], str] = {}
    skus_reservados: set[str] = set()
    for item in items:
        sku_original = str(item.get("sku", "")).strip()
        tiene_sku_interno = bool(sku_original)
        codigo_proveedor = str(item.get("codigo_proveedor") or sku_original).strip()
        codigo_base = str(item.get("codigo_base") or "").strip()
        sku_original = sku_original or codigo_proveedor or codigo_base
        cantidad = int(item.get("cantidad", 0))
        if not sku_original or cantidad <= 0:
            raise ValueError("Cada línea debe tener un código y una cantidad mayor que cero")
        try:
            precio_venta = Decimal(str(item.get("precio_venta")))
            precio_costo_value = item.get("precio_costo")
            precio_costo = (
                Decimal(str(precio_costo_value))
                if precio_costo_value is not None
                else None
            )
        except InvalidOperation as exc:
            raise ValueError(f"Los precios del producto {sku_original} no son válidos") from exc
        if not precio_venta.is_finite() or precio_venta < 0:
            raise ValueError(f"Ingresa un precio de venta válido para {sku_original}")
        if precio_costo is not None and (
            not precio_costo.is_finite() or precio_costo < 0
        ):
            raise ValueError(f"El costo de compra de {sku_original} no es válido")
        nombre = str(item.get("nombre", "")).strip()
        marca = str(item.get("marca", "")).strip()
        grupo = str(
            item.get("grupo_producto") or codigo_base or codigo_proveedor or sku_original
        ).strip() or sku_original
        talla = str(item.get("talla") or "").strip() or None
        color = str(item.get("color") or "").strip() or None
        if codigo_base and len(codigo_base) > 50:
            raise ValueError(f"El código base de {sku_original} admite hasta 50 caracteres")
        if talla and len(talla) > 10:
            raise ValueError(f"La talla de {sku_original} admite hasta 10 caracteres")
        if color and len(color) > 30:
            raise ValueError(f"El color de {sku_original} admite hasta 30 caracteres")

        variante_key = (
            grupo.casefold(),
            sku_original.casefold(),
            codigo_base.casefold(),
            (talla or "").casefold(),
            (color or "").casefold(),
        )
        sku = variantes_procesadas.get(variante_key, sku_original)
        if variante_key not in variantes_procesadas:
            if not tiene_sku_interno or sku.casefold() in skus_reservados:
                sku = _variant_sku_base(codigo_base or codigo_proveedor, talla, color)
                suffix_number = 1
                while sku.casefold() in skus_reservados:
                    suffix_number += 1
                    sku = _variant_sku_base(
                        codigo_base or codigo_proveedor,
                        talla,
                        color,
                    )[: 50 - len(str(suffix_number)) - 1] + f"-{suffix_number}"
            variantes_procesadas[variante_key] = sku
            skus_reservados.add(sku.casefold())

        if sku in precios and precios[sku] != (precio_venta, precio_costo):
            raise ValueError(
                f"Las líneas de {codigo_proveedor or sku_original} tienen precios distintos; "
                "usa el mismo precio por variante"
            )
        if sku in datos_producto:
            previous = datos_producto[sku]
            if (
                grupo != previous["grupo_producto"]
                or (nombre and previous["nombre"] and nombre.casefold() != previous["nombre"].casefold())
                or (marca and previous["marca"] and marca.casefold() != previous["marca"].casefold())
                or (
                    codigo_base
                    and previous["codigo_base"]
                    and codigo_base.casefold() != previous["codigo_base"].casefold()
                )
            ):
                raise ValueError(
                    f"Las líneas del SKU proveedor {codigo_proveedor or sku_original} tienen datos de producto distintos"
                )
            nombre = nombre or previous["nombre"] or ""
            marca = marca or previous["marca"] or ""
            codigo_base = codigo_base or previous["codigo_base"] or ""
        else:
            orden_skus.append(sku)
        datos_producto[sku] = {
            "nombre": nombre,
            "marca": marca,
            "codigo_base": codigo_base,
            "grupo_producto": grupo,
            "talla": talla,
            "color": color,
            "codigo_proveedor": codigo_proveedor,
            "sku_generado": not tiene_sku_interno or sku != sku_original,
        }
        grupo_actual = grupos_producto.get(grupo)
        if grupo_actual is not None:
            if (
                (nombre and grupo_actual["nombre"] and grupo_actual["nombre"].casefold() != nombre.casefold())
                or (marca and grupo_actual["marca"] and grupo_actual["marca"].casefold() != marca.casefold())
                or (
                    codigo_base
                    and grupo_actual["codigo_base"]
                    and codigo_base.casefold() != grupo_actual["codigo_base"].casefold()
                )
            ):
                raise ValueError(
                    "Las variantes de un producto deben compartir nombre, marca y código base"
                )
            nombre = nombre or grupo_actual["nombre"]
            marca = marca or grupo_actual["marca"]
            codigo_base = codigo_base or grupo_actual["codigo_base"]
            datos_producto[sku]["nombre"] = nombre
            datos_producto[sku]["marca"] = marca
            datos_producto[sku]["codigo_base"] = codigo_base
        grupos_producto[grupo] = {
            "nombre": nombre,
            "marca": marca,
            "codigo_base": codigo_base,
        }
        cantidades[sku] = cantidades.get(sku, 0) + cantidad
        precios[sku] = (precio_venta, precio_costo)
    if not cantidades:
        raise ValueError("Agrega al menos un producto antes de aprobar la factura")

    connection = conectar_mariadb()
    cursor = connection.cursor(dictionary=True)
    try:
        asegurar_esquema_producto(cursor)
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS ingreso_factura_aprobada (
                factura_id VARCHAR(24) NOT NULL,
                aprobada_por INT NOT NULL,
                fecha_aprobacion DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (factura_id),
                CONSTRAINT fk_ingreso_factura_usuario
                    FOREIGN KEY (aprobada_por) REFERENCES usuario (id_usuario)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        connection.commit()
        connection.start_transaction()
        try:
            cursor.execute(
                """
                INSERT INTO ingreso_factura_aprobada (factura_id, aprobada_por)
                VALUES (%s, %s)
                """,
                (factura_id, id_usuario),
            )
        except IntegrityError:
            connection.rollback()
            cursor.execute(
                "SELECT factura_id FROM ingreso_factura_aprobada WHERE factura_id = %s",
                (factura_id,),
            )
            if cursor.fetchone() is not None:
                return {"ya_aplicada": True, "items": []}
            raise

        movimientos: list[dict[str, Any]] = []
        productos: list[dict[str, Any]] = []
        productos_por_grupo: dict[str, int] = {}
        marcas_por_grupo: dict[str, int] = {}
        for sku in orden_skus:
            cantidad = cantidades[sku]
            datos = datos_producto[sku]
            grupo = datos["grupo_producto"]
            codigo_base = datos["codigo_base"] or ""
            codigo_proveedor = datos["codigo_proveedor"] or sku
            talla = datos["talla"] or ""
            color = datos["color"] or ""
            marca = datos["marca"] or ""
            nombre = datos["nombre"] or ""
            columnas_variante = """
                SELECT vp.id_variante, vp.sku, vp.codigo_proveedor,
                       vp.talla, vp.color, p.id_producto, p.nombre, p.activo,
                       p.id_marca, p.codigo_base, TRIM(m.nombre) AS marca
                FROM variante_producto AS vp
                INNER JOIN producto AS p ON p.id_producto = vp.id_producto
                LEFT JOIN marca AS m ON m.id_marca = p.id_marca
            """
            producto = None
            sku_consultado = False
            if (
                not datos["sku_generado"]
                and sku.casefold() != codigo_proveedor.casefold()
            ):
                cursor.execute(
                    columnas_variante
                    + """
                    WHERE LOWER(TRIM(vp.sku)) = LOWER(%s)
                    FOR UPDATE
                    """,
                    (sku,),
                )
                producto = cursor.fetchone()
                sku_consultado = True
            if codigo_proveedor and producto is None:
                cursor.execute(
                    columnas_variante
                    + """
                    WHERE LOWER(COALESCE(NULLIF(TRIM(vp.codigo_proveedor), ''), TRIM(vp.sku))) = LOWER(%s)
                      AND LOWER(COALESCE(TRIM(vp.talla), '')) = LOWER(%s)
                      AND LOWER(COALESCE(TRIM(vp.color), '')) = LOWER(%s)
                      AND (%s = '' OR LOWER(TRIM(m.nombre)) = LOWER(%s))
                    ORDER BY vp.id_variante
                    LIMIT 1
                    FOR UPDATE
                    """,
                    (
                        codigo_proveedor,
                        talla,
                        color,
                        marca,
                        marca,
                    ),
                )
                producto = cursor.fetchone()
            if producto is None and not sku_consultado:
                cursor.execute(
                    columnas_variante
                    + """
                    WHERE LOWER(TRIM(vp.sku)) = LOWER(%s)
                    FOR UPDATE
                    """,
                    (sku,),
                )
                producto = cursor.fetchone()
                sku_consultado = True
            producto_padre = None
            if producto is None and codigo_base:
                cursor.execute(
                    columnas_variante
                    + """
                    WHERE LOWER(TRIM(p.codigo_base)) = LOWER(%s)
                      AND LOWER(COALESCE(TRIM(vp.talla), '')) = LOWER(%s)
                      AND LOWER(COALESCE(TRIM(vp.color), '')) = LOWER(%s)
                    ORDER BY vp.id_variante
                    LIMIT 1
                    FOR UPDATE
                    """,
                    (codigo_base, talla, color),
                )
                producto = cursor.fetchone()
                if producto is None:
                    cursor.execute(
                        """
                        SELECT p.id_producto, p.nombre, p.activo, p.id_marca,
                               p.codigo_base, TRIM(m.nombre) AS marca
                        FROM producto AS p
                        LEFT JOIN marca AS m ON m.id_marca = p.id_marca
                        WHERE LOWER(TRIM(p.codigo_base)) = LOWER(%s)
                        LIMIT 1
                        FOR UPDATE
                        """,
                        (codigo_base,),
                    )
                    producto_padre = cursor.fetchone()

            if producto is not None:
                talla_existente = str(producto.get("talla") or "").strip()
                color_existente = str(producto.get("color") or "").strip()
                talla_distinta = bool(talla) and talla.casefold() != talla_existente.casefold()
                color_distinto = bool(color) and color.casefold() != color_existente.casefold()
                if talla_distinta or color_distinto:
                    producto_padre = producto
                    producto = None

            if producto is None and producto_padre is None and codigo_proveedor:
                cursor.execute(
                    columnas_variante
                    + """
                    WHERE LOWER(COALESCE(NULLIF(TRIM(vp.codigo_proveedor), ''), TRIM(vp.sku))) = LOWER(%s)
                      AND (%s = '' OR LOWER(TRIM(m.nombre)) = LOWER(%s))
                    ORDER BY vp.id_variante
                    LIMIT 1
                    FOR UPDATE
                    """,
                    (codigo_proveedor, marca, marca),
                )
                producto_padre = cursor.fetchone()

            if producto is not None and not producto["activo"]:
                raise LookupError(f"El producto con el código {codigo_proveedor} está inactivo")
            if producto_padre is not None and not producto_padre["activo"]:
                raise LookupError(
                    f"El producto con el código {codigo_proveedor} está inactivo"
                )
            if (
                producto_padre is not None
                and marca
                and producto_padre.get("marca")
                and marca.casefold() != str(producto_padre["marca"]).casefold()
            ):
                raise ValueError(
                    f"El código base {codigo_base or codigo_proveedor} pertenece a otra marca"
                )

            id_producto_existente = (
                int(producto["id_producto"])
                if producto is not None
                else (
                    int(producto_padre["id_producto"])
                    if producto_padre is not None
                    else productos_por_grupo.get(grupo)
                )
            )
            if (
                id_producto_existente is not None
                and grupo in productos_por_grupo
                and productos_por_grupo[grupo] != id_producto_existente
            ):
                raise ValueError("Las variantes asociadas deben pertenecer al mismo producto")

            generar_sku_variante = producto is None
            if producto_padre is not None or datos["sku_generado"]:
                sku_base = _variant_sku_base(
                    codigo_base or codigo_proveedor,
                    talla or None,
                    color or None,
                )
            else:
                sku_base = sku
            sku_interno = sku
            if generar_sku_variante:
                reserved_for_other_lines = set(skus_reservados)
                reserved_for_other_lines.discard(sku.casefold())
                sku_interno = _unique_variant_sku(
                    cursor,
                    sku_base,
                    reserved_for_other_lines,
                )
                skus_reservados.discard(sku.casefold())
                skus_reservados.add(sku_interno.casefold())

            if producto is None:
                if producto_padre is not None:
                    nombre = str(producto_padre["nombre"])
                    marca = str(producto_padre.get("marca") or marca)
                elif grupo in productos_por_grupo:
                    nombre = nombre or grupos_producto[grupo]["nombre"]
                    marca = marca or grupos_producto[grupo]["marca"]
                else:
                    if not nombre or len(nombre) > 100:
                        raise ValueError(
                            f"El producto nuevo {codigo_proveedor} necesita un nombre de hasta 100 caracteres"
                        )
                    if not marca or len(marca) > 50:
                        raise ValueError(
                            f"El producto nuevo {codigo_proveedor} necesita una marca de hasta 50 caracteres"
                        )

                if not nombre or len(nombre) > 100:
                    raise ValueError(
                        f"El producto nuevo {codigo_proveedor} necesita un nombre de hasta 100 caracteres"
                    )

                if producto_padre is not None:
                    id_producto = int(producto_padre["id_producto"])
                    id_marca = int(producto_padre["id_marca"])
                    nombre = str(producto_padre["nombre"])
                    productos_por_grupo[grupo] = id_producto
                    marcas_por_grupo[grupo] = id_marca
                elif grupo in productos_por_grupo:
                    id_producto = productos_por_grupo[grupo]
                    id_marca = marcas_por_grupo[grupo]
                else:
                    cursor.execute(
                        """
                        SELECT id_marca
                        FROM marca
                        WHERE LOWER(TRIM(nombre)) = LOWER(%s)
                        LIMIT 1
                        FOR UPDATE
                        """,
                        (marca,),
                    )
                    marca_row = cursor.fetchone()
                    if marca_row is None:
                        cursor.execute(
                            "INSERT INTO marca (nombre) VALUES (%s)",
                            (marca,),
                        )
                        id_marca = int(cursor.lastrowid)
                    else:
                        id_marca = int(marca_row["id_marca"])

                    cursor.execute(
                        """
                        INSERT INTO producto (
                            id_marca, codigo_base, nombre, descripcion,
                            precio_venta, costo_adquisicion
                        )
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            id_marca,
                            codigo_base or sku_interno,
                            nombre,
                            "Ingreso desde factura",
                            precios[sku][0],
                            precios[sku][1],
                        ),
                    )
                    id_producto = int(cursor.lastrowid)
                    productos_por_grupo[grupo] = id_producto
                    marcas_por_grupo[grupo] = id_marca
                cursor.execute(
                    """
                    INSERT INTO variante_producto (
                        id_producto, sku, codigo_proveedor, talla, color,
                        stock_actual
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (
                        id_producto,
                        sku_interno,
                        codigo_proveedor,
                        talla or None,
                        color or None,
                        cantidad,
                    ),
                )
                id_variante = int(cursor.lastrowid)
                nombre_producto = nombre
            else:
                id_variante = int(producto["id_variante"])
                id_producto = int(producto["id_producto"])
                nombre_producto = producto["nombre"]
                if datos["marca"] and producto["marca"] and (
                    str(datos["marca"]).casefold() != str(producto["marca"]).casefold()
                ):
                    raise ValueError(f"El SKU proveedor {codigo_proveedor} pertenece a otra marca")
                productos_por_grupo[grupo] = id_producto
                marcas_por_grupo[grupo] = int(producto["id_marca"])
                cursor.execute(
                    """
                    UPDATE variante_producto
                    SET stock_actual = stock_actual + %s,
                        codigo_proveedor = COALESCE(
                            NULLIF(TRIM(codigo_proveedor), ''),
                            %s
                        )
                    WHERE id_variante = %s
                    """,
                    (cantidad, codigo_proveedor, id_variante),
                )

            productos.append(
                {
                    "id_producto": id_producto,
                    "nombre": nombre_producto,
                    "precio_venta": precios[sku][0],
                    "precio_costo": precios[sku][1],
                }
            )
            cursor.execute(
                """
                INSERT INTO movimiento_stock
                    (id_variante, tipo, cantidad, referencia, id_usuario)
                VALUES (%s, 'Entrada', %s, %s, %s)
                """,
                (id_variante, cantidad, f"Factura {factura_id}", id_usuario),
            )
            movimientos.append(
                {
                    "sku": sku_interno if producto is None else producto.get("sku", sku),
                    "codigo_proveedor": codigo_proveedor,
                    "nombre": nombre_producto,
                    "cantidad": cantidad,
                }
            )

        precios_producto: dict[int, dict[str, Any]] = {}
        for producto in productos:
            id_producto = producto["id_producto"]
            previous = precios_producto.get(id_producto)
            current = (producto["precio_venta"], producto["precio_costo"])
            if previous is not None and (
                previous["precio_venta"] != current[0]
                or (
                    current[1] is not None
                    and previous["precio_costo"] is not None
                    and previous["precio_costo"] != current[1]
                )
            ):
                raise ValueError(
                    f"Las variantes de {producto['nombre']} tienen precios distintos"
                )
            precios_producto[id_producto] = {
                "nombre": producto["nombre"],
                "precio_venta": current[0],
                "precio_costo": current[1]
                if current[1] is not None
                else (previous or {}).get("precio_costo"),
            }

        for id_producto, precio in precios_producto.items():
            cursor.execute(
                """
                UPDATE producto
                SET precio_venta = %s,
                    costo_adquisicion = COALESCE(%s, costo_adquisicion)
                WHERE id_producto = %s
                """,
                (
                    precio["precio_venta"],
                    precio["precio_costo"],
                    id_producto,
                ),
            )

        connection.commit()
        return {"ya_aplicada": False, "items": movimientos}
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()
