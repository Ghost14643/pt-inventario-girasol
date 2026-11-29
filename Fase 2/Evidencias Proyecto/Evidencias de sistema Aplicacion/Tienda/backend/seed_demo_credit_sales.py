from __future__ import annotations

import argparse
import os
from decimal import Decimal, ROUND_CEILING
from typing import Any

from backend.db.mariadb import conectar_mariadb
from backend.logica.credito import asegurar_esquema_credito, perfil_clienta
from backend.logica.ventas import registrar_venta

NUMERO_CLIENTAS_DEMO = 4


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


def _leer_clientas_autorizadas() -> list[dict[str, Any]]:
    print(
        "Ingresa los cuatro RUT y nombres exactos autorizados para la demostración. "
        "No se cambiarán sus datos personales ni sus topes."
    )
    clients = []
    seen_ruts = set()
    for index in range(1, NUMERO_CLIENTAS_DEMO + 1):
        rut_value = input(f"RUT de clienta {index} (ejemplo 12345678-9): ").strip()
        normalized_rut = rut_value.replace(".", "")
        if "-" not in normalized_rut:
            raise ValueError("Ingresa el RUT con dígito verificador, por ejemplo 12345678-9")
        number_value, dv = normalized_rut.rsplit("-", 1)
        if not number_value.isdigit() or len(dv) != 1:
            raise ValueError("El RUT ingresado no tiene un formato válido")
        rut = int(number_value)
        expected_dv = _rut_dv(rut)
        if dv.upper() != expected_dv:
            raise ValueError(f"El dígito verificador del RUT {rut_value} no es válido")
        if rut in seen_ruts:
            raise ValueError("No ingreses el mismo RUT más de una vez")
        name = input(f"Nombre exacto registrado para RUT {rut_value}: ").strip()
        if not name:
            raise ValueError("El nombre de la clienta no puede estar vacío")
        clients.append({"rut": rut, "dv": expected_dv, "nombre": name})
        seen_ruts.add(rut)
    return clients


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
    clients = _leer_clientas_autorizadas()
    connection = conectar_mariadb()
    cursor = connection.cursor(dictionary=True)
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
                SELECT nombre, dvrut_cliente, activo
                FROM cliente
                WHERE rut_cliente = %s
                """,
                (client["rut"],),
            )
            existing = cursor.fetchone()
            if existing is None:
                raise RuntimeError(
                    f"No existe la clienta autorizada con RUT {client['rut']}-{client['dv']}"
                )
            if (
                str(existing["nombre"]).strip().casefold()
                != client["nombre"].casefold()
                or str(existing["dvrut_cliente"]).strip().upper() != client["dv"]
                or not int(existing["activo"] or 0)
            ):
                raise RuntimeError(
                    f"El registro de RUT {client['rut']}-{client['dv']} no coincide "
                    "con la clienta autorizada o está inactivo; no se modificó"
                )

            cursor.execute(
                "SELECT estado, id_venta FROM demo_credit_seed WHERE rut_cliente = %s",
                (client["rut"],),
            )
            demo_record = cursor.fetchone()
            client["ya_tiene_venta_demo"] = (
                demo_record is not None
                and demo_record["estado"] == "completado"
                and demo_record["id_venta"] is not None
            )
            if demo_record is not None and not client["ya_tiene_venta_demo"]:
                raise RuntimeError(
                    f"El seed de {client['nombre']} quedó pendiente de revisión; "
                    "no se creará otra venta para evitar duplicados"
                )

        connection.commit()
        employee_rut = f"{employee['rut_usuario']}-{employee['dvrut_usuario']}"
        return clients, employee_rut, products
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()


def _marcar_venta_demo(rut_cliente: int, id_venta: int | None = None) -> None:
    connection = conectar_mariadb()
    cursor = connection.cursor()
    try:
        if id_venta is None:
            cursor.execute(
                """
                INSERT INTO demo_credit_seed (rut_cliente, estado)
                VALUES (%s, 'pendiente')
                """,
                (rut_cliente,),
            )
        else:
            cursor.execute(
                """
                UPDATE demo_credit_seed
                SET id_venta = %s, estado = 'completado'
                WHERE rut_cliente = %s AND estado = 'pendiente'
                """,
                (id_venta, rut_cliente),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(
                    f"No se pudo completar el registro demo de la clienta RUT {rut_cliente}"
                )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()


def crear_ventas_demo() -> None:
    clients, employee_rut, products = _crear_o_validar_clientas()
    stock_reservado: dict[int, int] = {}
    sales = []
    for client in clients:
        if client["ya_tiene_venta_demo"]:
            print(f"Se conserva la venta demo existente: {client['nombre']}")
            continue

        profile = perfil_clienta(client["rut"])
        if profile["bloqueada"]:
            raise RuntimeError(
                f"{client['nombre']} tiene cuotas vencidas; no se generará una venta demo"
            )
        product, subtotal, pie = _elegir_producto(
            products,
            int(profile["credito_disponible"]),
            stock_reservado,
        )
        sales.append((client, product, subtotal, pie))

    for client, product, subtotal, pie in sales:
        _marcar_venta_demo(client["rut"])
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
        _marcar_venta_demo(client["rut"], sale["id"])
        credit = sale.get("credito", {})
        print(
            f"Venta demo {sale['id']} para {client['nombre']}: "
            f"{product['sku']}, total ${subtotal}, saldo financiado "
            f"${credit.get('saldo_financiado', 0)}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Crea ventas de crédito ficticias para cuatro clientas autorizadas "
            "de la base de demostración. Los RUT y nombres se solicitan al ejecutar."
        )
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
