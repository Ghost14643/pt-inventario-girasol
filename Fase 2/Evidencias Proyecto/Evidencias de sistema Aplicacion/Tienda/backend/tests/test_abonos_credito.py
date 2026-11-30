from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from backend.logica.credito import registrar_abono
import server


class FakeCursor:
    def __init__(self) -> None:
        self.row = None
        self.rows = []
        self.lastrowid = 41
        self.abono_params = None

    def execute(self, statement: str, params: tuple[object, ...] = ()) -> None:
        normalized = " ".join(statement.split())
        if normalized.startswith("SELECT id_credito FROM credito"):
            self.row = {"id_credito": 3}
        elif normalized.startswith("SELECT q.id_cuota_credito"):
            self.rows = [
                {
                    "id_cuota_credito": 7,
                    "numero_cuota": 1,
                    "monto_cuota": Decimal("10000"),
                    "fecha_vencimiento": date.today(),
                    "pagado": Decimal("0"),
                }
            ]
        elif normalized.startswith("INSERT INTO abono_credito"):
            self.abono_params = params
        elif normalized.startswith("SELECT COUNT(*) AS pendientes"):
            self.row = {"pendientes": 0}
        elif normalized.startswith("SELECT id_estado_credito"):
            self.row = {"id_estado_credito": 2}
        elif normalized.startswith(
            "INSERT INTO detalle_abono_credito"
        ) or normalized.startswith("UPDATE cuota_credito") or normalized.startswith(
            "UPDATE credito"
        ):
            pass
        else:
            raise AssertionError(f"Unexpected query: {normalized}")

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows

    def close(self) -> None:
        pass


class FakeConnection:
    def __init__(self, cursor: FakeCursor) -> None:
        self.fake_cursor = cursor
        self.committed = False

    def cursor(self, **kwargs: object) -> FakeCursor:
        if kwargs.get("dictionary") is not True:
            raise AssertionError("Expected dictionary cursor")
        return self.fake_cursor

    def start_transaction(self) -> None:
        pass

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


class CreditPaymentMethodTests(unittest.TestCase):
    def test_api_passes_selected_method_to_payment_logic(self) -> None:
        request = server.CreditPaymentRequest(
            monto=Decimal("10000"),
            metodo_pago="credito",
        )
        with patch(
            "server.credito.registrar_abono",
            return_value={"id_abono": 41},
        ) as register:
            result = server.add_credit_payment(
                3,
                request,
                {"id_usuario": 5},
            )

        self.assertEqual(result, {"id_abono": 41})
        self.assertEqual(register.call_args.kwargs["metodo_pago"], "credito")

    def test_records_card_payment_method_with_credit_installment(self) -> None:
        cursor = FakeCursor()
        connection = FakeConnection(cursor)
        with (
            patch("backend.logica.credito._conexion", return_value=connection),
            patch("backend.logica.credito.asegurar_esquema_credito"),
        ):
            result = registrar_abono(
                3,
                monto=10000,
                id_usuario=5,
                metodo_pago="credito",
            )

        self.assertEqual(cursor.abono_params, (3, 5, Decimal("10000.00"), "credito"))
        self.assertEqual(result["metodo_pago"], "credito")
        self.assertEqual(result["saldo_pendiente"], 0)
        self.assertTrue(connection.committed)

    def test_rejects_unsupported_payment_method_before_connecting(self) -> None:
        with patch("backend.logica.credito._conexion") as connect:
            with self.assertRaisesRegex(ValueError, "medio de pago"):
                registrar_abono(
                    3,
                    monto=10000,
                    id_usuario=5,
                    metodo_pago="credito_girasol",
                )

        connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
