from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from mysql.connector import IntegrityError

from backend.db.mariadb import asegurar_esquema_producto, conectar_mariadb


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
    for item in items:
        sku = str(item.get("sku", "")).strip()
        cantidad = int(item.get("cantidad", 0))
        if not sku or cantidad <= 0:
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
            raise ValueError(f"Los precios del producto {sku} no son válidos") from exc
        if not precio_venta.is_finite() or precio_venta < 0:
            raise ValueError(f"Ingresa un precio de venta válido para {sku}")
        if precio_costo is not None and (
            not precio_costo.is_finite() or precio_costo < 0
        ):
            raise ValueError(f"El costo de compra de {sku} no es válido")
        if sku in precios and precios[sku] != (precio_venta, precio_costo):
            raise ValueError(
                f"Las líneas de {sku} tienen precios distintos; "
                "usa el mismo precio por código"
            )
        nombre = str(item.get("nombre", "")).strip()
        marca = str(item.get("marca", "")).strip()
        grupo = str(item.get("grupo_producto") or sku).strip() or sku
        talla = str(item.get("talla") or "").strip() or None
        color = str(item.get("color") or "").strip() or None
        if talla and len(talla) > 10:
            raise ValueError(f"La talla de {sku} admite hasta 10 caracteres")
        if color and len(color) > 30:
            raise ValueError(f"El color de {sku} admite hasta 30 caracteres")
        if sku in datos_producto:
            previous = datos_producto[sku]
            if (
                grupo != previous["grupo_producto"]
                or (nombre and previous["nombre"] and nombre.casefold() != previous["nombre"].casefold())
                or (marca and previous["marca"] and marca.casefold() != previous["marca"].casefold())
                or (talla and previous["talla"] and talla.casefold() != previous["talla"].casefold())
                or (color and previous["color"] and color.casefold() != previous["color"].casefold())
            ):
                raise ValueError(
                    f"Las líneas de {sku} tienen datos de producto o variante distintos"
                )
            nombre = nombre or previous["nombre"] or ""
            marca = marca or previous["marca"] or ""
            talla = talla or previous["talla"]
            color = color or previous["color"]
        else:
            orden_skus.append(sku)
        datos_producto[sku] = {
            "nombre": nombre,
            "marca": marca,
            "grupo_producto": grupo,
            "talla": talla,
            "color": color,
        }
        grupo_actual = grupos_producto.get(grupo)
        if grupo_actual is not None:
            if (
                (nombre and grupo_actual["nombre"] and grupo_actual["nombre"].casefold() != nombre.casefold())
                or (marca and grupo_actual["marca"] and grupo_actual["marca"].casefold() != marca.casefold())
            ):
                raise ValueError("Las variantes de un producto deben compartir nombre y marca")
            nombre = nombre or grupo_actual["nombre"]
            marca = marca or grupo_actual["marca"]
            datos_producto[sku]["nombre"] = nombre
            datos_producto[sku]["marca"] = marca
        grupos_producto[grupo] = {
            "nombre": nombre,
            "marca": marca,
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
            cursor.execute(
                """
                SELECT vp.id_variante, p.id_producto, p.nombre, p.activo,
                       p.id_marca, TRIM(m.nombre) AS marca
                FROM variante_producto AS vp
                INNER JOIN producto AS p ON p.id_producto = vp.id_producto
                LEFT JOIN marca AS m ON m.id_marca = p.id_marca
                WHERE LOWER(TRIM(vp.sku)) = LOWER(%s)
                FOR UPDATE
                """,
                (sku,),
            )
            producto = cursor.fetchone()
            if producto is not None and not producto["activo"]:
                raise LookupError(f"El producto con el código {sku} está inactivo")

            if producto is None:
                nombre = str(datos["nombre"] or "")
                marca = str(datos["marca"] or "")
                if not nombre or len(nombre) > 100:
                    raise ValueError(
                        f"El producto nuevo {sku} necesita un nombre de hasta 100 caracteres"
                    )
                if not marca or len(marca) > 50:
                    raise ValueError(
                        f"El producto nuevo {sku} necesita una marca de hasta 50 caracteres"
                    )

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
                id_producto = productos_por_grupo.get(grupo)
                if id_producto is None:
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
                            sku,
                            nombre,
                            "Ingreso desde factura",
                            precios[sku][0],
                            precios[sku][1],
                        ),
                    )
                    id_producto = int(cursor.lastrowid)
                    productos_por_grupo[grupo] = id_producto
                    marcas_por_grupo[grupo] = id_marca
                else:
                    if marca_row is None or int(marca_row["id_marca"]) != marcas_por_grupo[grupo]:
                        raise ValueError(
                            f"La variante {sku} no corresponde a la marca del producto"
                        )
                    nombre = grupos_producto[grupo]["nombre"]
                cursor.execute(
                    """
                    INSERT INTO variante_producto (
                        id_producto, sku, talla, color, stock_actual
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (id_producto, sku, datos["talla"], datos["color"], cantidad),
                )
                id_variante = int(cursor.lastrowid)
                nombre_producto = nombre
            else:
                id_variante = int(producto["id_variante"])
                id_producto = int(producto["id_producto"])
                nombre_producto = producto["nombre"]
                if grupo in productos_por_grupo and productos_por_grupo[grupo] != id_producto:
                    raise ValueError("Las variantes asociadas deben pertenecer al mismo producto")
                if datos["marca"] and producto["marca"] and (
                    str(datos["marca"]).casefold() != str(producto["marca"]).casefold()
                ):
                    raise ValueError(f"El SKU {sku} pertenece a otra marca")
                productos_por_grupo[grupo] = id_producto
                marcas_por_grupo[grupo] = int(producto["id_marca"])
                cursor.execute(
                    """
                    UPDATE variante_producto
                    SET stock_actual = stock_actual + %s
                    WHERE id_variante = %s
                    """,
                    (cantidad, id_variante),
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
                    "sku": sku,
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
