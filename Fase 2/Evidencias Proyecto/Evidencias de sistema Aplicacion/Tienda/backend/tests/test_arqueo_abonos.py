from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.logica.arqueo import _ventas_del_turno


class FakeCursor:
    def __init__(self) -> None:
        self.row = None
        self.rows = []

    def execute(self, statement: str, params: tuple[object, ...] = ()) -> None:
        normalized = " ".join(statement.split())
        if normalized.startswith("SHOW TABLES LIKE 'venta'"):
            self.row = {"table": "venta"}
        elif "FROM abono_credito" in normalized:
            self.rows = [
                {"metodo": "credito", "total": 5000},
                {"metodo": "otro", "total": 250},
            ]
        elif "FROM venta v" in normalized:
            self.rows = [
                {"metodo": "crédito", "cantidad": 1, "total": 4000},
                {"metodo": "crédito girasol", "cantidad": 1, "total": 8500},
                {"metodo": "débito", "cantidad": 0, "total": 1500},
                {"metodo": "efectivo", "cantidad": 1, "total": 2000},
            ]
        else:
            raise AssertionError(f"Unexpected query: {normalized}")

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows

    def close(self) -> None:
        pass


class FakeConnection:
    def __init__(self) -> None:
        self.fake_cursor = FakeCursor()

    def cursor(self, **kwargs: object) -> FakeCursor:
        if kwargs.get("dictionary") is not True:
            raise AssertionError("Expected dictionary cursor")
        return self.fake_cursor

    def commit(self) -> None:
        pass

    def close(self) -> None:
        pass


class CashRegisterCreditPaymentsTests(unittest.TestCase):
    def test_adds_credit_repayments_to_payment_method_without_inflating_sales(self) -> None:
        connection = FakeConnection()
        with (
            patch("backend.logica.arqueo.conectar_mydb", return_value=connection),
            patch("backend.logica.arqueo.asegurar_esquema_credito"),
        ):
            result = _ventas_del_turno("2026-11-29", "2026-11-29 09:00:00")

        self.assertEqual(result["total_credito"], 9000)
        self.assertEqual(result["total_debito"], 1500)
        self.assertEqual(result["total_efectivo"], 2000)
        self.assertEqual(result["total_credito_girasol"], 8500)
        self.assertEqual(result["total_otro"], 250)
        self.assertEqual(result["total_abonos_credito"], 5250)
        self.assertEqual(result["total_ventas"], 16000)
        self.assertEqual(result["ventas_cantidad"], 3)


if __name__ == "__main__":
    unittest.main()
