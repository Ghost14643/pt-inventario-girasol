from __future__ import annotations

import argparse
import os
from decimal import Decimal, ROUND_CEILING
from typing import Any

from backend.db.mariadb import conectar_mariadb
from backend.logica.credito import asegurar_esquema_credito, perfil_clienta
from backend.logica.ventas import registrar_venta

DEMO_MARKER = "DEMO_CREDIT_SEED_V1"
RUT_ANTIGUA = 10_999_999
RUT_NUEVA = 11_000_001


def _rut_dv(rut: int) -> str:
    total = 0
    factor = 2
    for digit in reversed(str(rut)):
        total += int(digit) * factor
        factor = 2 if factor == 7 else factor + 1
    check = 11 - total % 11
    return "0" if check == 11 else "K" if check == 10 else str(check)


def _redondear_arriba(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_CEILING))


def _elegir_producto(
    productos: list[dict[str, Any]],
    limite_disponible: int,
    stock_reservado: dict[int, int],
) -> tuple[dict[str, Any], int, int]:
    for producto in productos:
        id_variante = int(producto["id_variante"])
        stock = int(producto["stock_actual"] or 0) - stock_reservado.get(id_variante, 0)
        if stock <= 0:
            continue

        total = int(Decimal(str(producto["precio_venta"])))
        costo = Decimal(str(producto["costo_adquisicion"]))
        pie_minimo = max(
            _redondear_arriba(Decimal(total) * Decimal("0.40")),
            _redondear_arriba(costo),
        )
        financiado = total - pie_minimo
        if 0 < financiado <= limite_disponible:
            stock_reservado[id_variante] = stock_reservado.get(id_variante, 0) + 1
            return producto, total, pie_minimo
    raise RuntimeError(
        "No hay una variante activa con stock y costo configurado que permita "
        "crear una venta de crédito dentro del cupo disponible"
    )


def _crear_o_validar_clientas() -> tuple[list[dict[str, Any]], str, list[dict[str, Any]]]:
    connection = conectar_mariadb()
    cursor = connection.cursor(dictionary=True)
    clients = [
        {
            "rut": RUT_ANTIGUA,
            "dv": _rut_dv(RUT_ANTIGUA),
            "nombre": "CLIENTA DEMO ANTIGUA",
            "tope": 500_000,
        },
        {
            "rut": RUT_NUEVA,
            "dv": _rut_dv(RUT_NUEVA),
            "nombre": "CLIENTA DEMO NUEVA",
            "tope": 100_000,
        },
    ]
    try:
        asegurar_esquema_credito(cursor)
        cursor.execute(
            "SELECT rut_usuario, dvrut_usuario FROM usuario WHERE activo = 1 ORDER BY id_usuario LIMIT 1"
        )
        employee = cursor.fetchone()
        if employee is None:
            raise RuntimeError("No hay un usuario activo para asociar las ventas demo")

        cursor.execute(
            """
            SELECT vp.id_variante, vp.sku, vp.stock_actual,
                   p.precio_venta, p.costo_adquisicion
            FROM variante_producto vp
            JOIN producto p ON p.id_producto = vp.id_producto
            WHERE p.activo = 1
              AND vp.stock_actual > 0
              AND p.precio_venta > 0
              AND p.costo_adquisicion IS NOT NULL
            ORDER BY p.precio_venta DESC, vp.id_variante
            """
        )
        products = cursor.fetchall()
        if not products:
            raise RuntimeError(
                "No hay productos activos con stock y costo de adquisición configurado"
            )

        for client in clients:
            cursor.execute(
                """
                SELECT nombre, descripcion
                FROM cliente
                WHERE rut_cliente = %s
                """,
                (client["rut"],),
            )
            existing = cursor.fetchone()
            if existing is None:
                cursor.execute(
                    """
                    INSERT INTO cliente (
                        rut_cliente, dvrut_cliente, nombre, descripcion,
                        tope_credito, activo
                    )
                    VALUES (%s, %s, %s, %s, %s, 1)
                    """,
                    (
                        client["rut"],
                        client["dv"],
                        client["nombre"],
                        f"Datos ficticios de demostración. {DEMO_MARKER}",
                        client["tope"],
                    ),
                )
            elif (
                existing["nombre"] != client["nombre"]
                or DEMO_MARKER not in str(existing.get("descripcion") or "")
            ):
                raise RuntimeError(
                    f"El RUT reservado para {client['nombre']} ya pertenece a otro registro"
                )
            else:
                cursor.execute(
                    "UPDATE cliente SET tope_credito = %s WHERE rut_cliente = %s",
                    (client["tope"], client["rut"]),
                )

            cursor.execute(
                "SELECT COUNT(*) AS total FROM credito cr JOIN venta v ON v.id_venta = cr.id_venta WHERE v.rut_cliente = %s",
                (client["rut"],),
            )
            client["ya_tiene_venta_demo"] = int(cursor.fetchone()["total"]) > 0

        connection.commit()
        employee_rut = f"{employee['rut_usuario']}-{employee['dvrut_usuario']}"
        return clients, employee_rut, products
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()


def crear_ventas_demo() -> None:
    clients, employee_rut, products = _crear_o_validar_clientas()
    stock_reservado: dict[int, int] = {}
    for client in clients:
        if client["ya_tiene_venta_demo"]:
            print(f"Se conserva la hoja demo existente: {client['nombre']}")
            continue

        profile = perfil_clienta(client["rut"])
        product, subtotal, pie = _elegir_producto(
            products,
            int(profile["credito_disponible"]),
            stock_reservado,
        )
        sale = registrar_venta(
            subtotal=subtotal,
            productos=[{"sku": product["sku"], "cantidad": 1}],
            descuento_total=0,
            metodo_pago="credito_girasol",
            rut_empleado=employee_rut,
            cliente_rut=f"{client['rut']}-{client['dv']}",
            pie_credito=pie,
            cuotas_credito=3,
        )
        credit = sale.get("credito", {})
        print(
            f"Venta demo {sale['id']} para {client['nombre']}: "
            f"{product['sku']}, total ${subtotal}, saldo financiado "
            f"${credit.get('saldo_financiado', 0)}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Crea dos ventas de crédito ficticias en la base de demostración."
    )
    parser.add_argument(
        "--confirm-demo-database",
        required=True,
        help="Escribe el nombre exacto de la base que confirmas que es de demostración.",
    )
    args = parser.parse_args()
    database_name = os.getenv("DB_DATABASE", "tienda_online")
    if args.confirm_demo_database != database_name:
        parser.error(
            f"La confirmación {args.confirm_demo_database!r} no coincide con "
            f"DB_DATABASE={database_name!r}; no se modificó la base."
        )
    print(f"Base confirmada para datos ficticios: {database_name}")
    crear_ventas_demo()


if __name__ == "__main__":
    main()
