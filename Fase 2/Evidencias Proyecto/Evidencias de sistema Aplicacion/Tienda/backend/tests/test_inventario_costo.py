from __future__ import annotations

import unittest
from decimal import Decimal
from unittest.mock import patch

from backend.logica.inventario import actualizar_costo_adquisicion


class FakeCursor:
    def __init__(self, exists: bool) -> None:
        self.exists = exists
        self.row = None
        self.updated_cost = None

    def execute(self, statement: str, params: tuple[object, ...]) -> None:
        if statement.startswith("SELECT id_producto"):
            self.row = {"id_producto": int(params[0])} if self.exists else None
        elif statement.startswith("UPDATE producto SET costo_adquisicion"):
            self.updated_cost = params

    def fetchone(self):
        return self.row

    def close(self) -> None:
        pass


class FakeConnection:
    def __init__(self, exists: bool = True) -> None:
        self.fake_cursor = FakeCursor(exists)
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, **kwargs: object) -> FakeCursor:
        if kwargs.get("dictionary") is not True:
            raise AssertionError("Expected dictionary cursor")
        return self.fake_cursor

    def start_transaction(self) -> None:
        pass

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        pass


class UpdateInventoryCostTests(unittest.TestCase):
    def test_saves_cost_for_all_variants_of_product(self) -> None:
        connection = FakeConnection()
        with (
            patch("backend.logica.inventario._connection", return_value=connection),
            patch("backend.logica.inventario.asegurar_esquema_credito"),
        ):
            result = actualizar_costo_adquisicion(7, Decimal("12990.50"))

        self.assertEqual(
            result,
            {"id_producto": 7, "costo_adquisicion": 12990.5},
        )
        self.assertEqual(
            connection.fake_cursor.updated_cost,
            (Decimal("12990.50"), 7),
        )
        self.assertEqual(connection.commits, 2)

    def test_rejects_negative_cost_without_connecting(self) -> None:
        with patch("backend.logica.inventario._connection") as connect:
            with self.assertRaisesRegex(ValueError, "no negativo"):
                actualizar_costo_adquisicion(7, -1)

        connect.assert_not_called()

    def test_reports_missing_product(self) -> None:
        connection = FakeConnection(exists=False)
        with (
            patch("backend.logica.inventario._connection", return_value=connection),
            patch("backend.logica.inventario.asegurar_esquema_credito"),
        ):
            with self.assertRaisesRegex(LookupError, "Producto no encontrado"):
                actualizar_costo_adquisicion(7, 1000)

        self.assertEqual(connection.rollbacks, 1)


if __name__ == "__main__":
    unittest.main()
