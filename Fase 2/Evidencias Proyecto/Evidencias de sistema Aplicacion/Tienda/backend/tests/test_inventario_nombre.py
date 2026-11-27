from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.logica.inventario import actualizar_nombre_producto


class FakeCursor:
    def __init__(self, exists: bool) -> None:
        self.exists = exists
        self.row: dict[str, int] | None = None
        self.updated_name: str | None = None

    def execute(self, statement: str, params: tuple[object, ...]) -> None:
        if statement.startswith("SELECT id_producto"):
            self.row = {"id_producto": int(params[0])} if self.exists else None
        elif statement.startswith("UPDATE producto"):
            self.updated_name = str(params[0])

    def fetchone(self) -> dict[str, int] | None:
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

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        pass


class UpdateInventoryNameTests(unittest.TestCase):
    def test_updates_name_after_trimming(self) -> None:
        connection = FakeConnection()
        with patch(
            "backend.logica.inventario._connection",
            return_value=connection,
        ):
            result = actualizar_nombre_producto(7, "  Camisa corregida  ")

        self.assertEqual(result, {"id_producto": 7, "nombre": "Camisa corregida"})
        self.assertEqual(connection.fake_cursor.updated_name, "Camisa corregida")
        self.assertEqual(connection.commits, 1)

    def test_rejects_blank_name_without_connecting(self) -> None:
        with patch("backend.logica.inventario._connection") as connect:
            with self.assertRaisesRegex(ValueError, "nombre es obligatorio"):
                actualizar_nombre_producto(7, "   ")

        connect.assert_not_called()

    def test_reports_missing_product(self) -> None:
        connection = FakeConnection(exists=False)
        with patch(
            "backend.logica.inventario._connection",
            return_value=connection,
        ):
            with self.assertRaisesRegex(LookupError, "Producto no encontrado"):
                actualizar_nombre_producto(7, "Nombre")

        self.assertEqual(connection.rollbacks, 1)


if __name__ == "__main__":
    unittest.main()
