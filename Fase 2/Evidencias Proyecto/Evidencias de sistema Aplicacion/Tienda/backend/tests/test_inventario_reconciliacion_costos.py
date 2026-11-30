from __future__ import annotations

import unittest
from decimal import Decimal
from unittest.mock import patch

from backend.logica.inventario import completar_costos_desde_facturas_aprobadas


class FakeCursor:
    def __init__(self, candidates: dict[str, list[dict[str, object]]], pending: int) -> None:
        self.candidates = candidates
        self.pending = pending
        self.rows: list[dict[str, object]] = []
        self.row: dict[str, int] | None = None
        self.rowcount = 0
        self.updated: list[tuple[Decimal, int]] = []

    def execute(self, statement: str, params: tuple[object, ...] = ()) -> None:
        normalized_statement = statement.strip()
        if normalized_statement.startswith("SELECT COUNT(*)"):
            self.row = {"pendientes": self.pending}
        elif normalized_statement.startswith("SELECT DISTINCT"):
            self.rows = self.candidates.get(str(params[0]), [])
        elif normalized_statement.startswith("UPDATE producto"):
            cost, product_id = params
            self.updated.append((cost, int(product_id)))
            self.rowcount = 1
        else:
            raise AssertionError(f"Unexpected query: {statement}")

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows

    def close(self) -> None:
        pass


class FakeConnection:
    def __init__(self, cursor: FakeCursor) -> None:
        self.fake_cursor = cursor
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


class ReconcileInventoryCostsTests(unittest.TestCase):
    def _run(
        self,
        invoices: list[dict[str, object]],
        candidates: dict[str, list[dict[str, object]]],
        pending: int,
    ) -> tuple[dict[str, object], FakeCursor]:
        cursor = FakeCursor(candidates, pending)
        connection = FakeConnection(cursor)
        with (
            patch("backend.logica.inventario._connection", return_value=connection),
            patch("backend.logica.inventario.asegurar_esquema_credito"),
        ):
            result = completar_costos_desde_facturas_aprobadas(invoices)
        return result, cursor

    def test_uses_latest_approved_invoice_for_missing_cost(self) -> None:
        candidates = {
            "SUP-1": [
                {
                    "id_producto": 7,
                    "nombre": "Blusa",
                    "costo_adquisicion": None,
                }
            ]
        }
        invoices = [
            {
                "id": "latest",
                "items": [
                    {
                        "sku": "SUP-1",
                        "codigo_proveedor": "SUP-1",
                        "precio_costo": "12990",
                    }
                ],
            },
            {
                "id": "older",
                "items": [
                    {
                        "sku": "SUP-1",
                        "codigo_proveedor": "SUP-1",
                        "precio_costo": "9990",
                    }
                ],
            },
        ]

        result, cursor = self._run(invoices, candidates, pending=1)

        self.assertEqual(cursor.updated, [(Decimal("12990"), 7)])
        self.assertEqual(len(result["productos_actualizados"]), 1)
        self.assertEqual(result["productos_actualizados"][0]["factura_id"], "latest")
        self.assertEqual(result["pendientes_revision"], 0)

    def test_does_not_replace_an_existing_cost(self) -> None:
        candidates = {
            "SUP-1": [
                {
                    "id_producto": 7,
                    "nombre": "Blusa",
                    "costo_adquisicion": Decimal("8000"),
                }
            ]
        }
        invoices = [
            {
                "id": "latest",
                "items": [
                    {
                        "sku": "SUP-1",
                        "codigo_proveedor": "SUP-1",
                        "precio_costo": "12990",
                    }
                ],
            }
        ]

        result, cursor = self._run(invoices, candidates, pending=1)

        self.assertEqual(cursor.updated, [])
        self.assertEqual(result["productos_actualizados"], [])
        self.assertEqual(result["pendientes_revision"], 1)

    def test_skips_ambiguous_product_matches(self) -> None:
        candidates = {
            "SUP-1": [
                {
                    "id_producto": 7,
                    "nombre": "Blusa A",
                    "costo_adquisicion": None,
                },
                {
                    "id_producto": 8,
                    "nombre": "Blusa B",
                    "costo_adquisicion": None,
                },
            ]
        }
        invoices = [
            {
                "id": "latest",
                "items": [
                    {
                        "sku": "SUP-1",
                        "codigo_proveedor": "SUP-1",
                        "precio_costo": "12990",
                    }
                ],
            }
        ]

        result, cursor = self._run(invoices, candidates, pending=2)

        self.assertEqual(cursor.updated, [])
        self.assertEqual(result["productos_actualizados"], [])
        self.assertEqual(result["pendientes_revision"], 2)
        self.assertEqual(result["coincidencias_ambiguas"], 1)


if __name__ == "__main__":
    unittest.main()
