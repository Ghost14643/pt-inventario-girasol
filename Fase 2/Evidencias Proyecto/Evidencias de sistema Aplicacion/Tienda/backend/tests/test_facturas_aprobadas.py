from __future__ import annotations

import unittest
from unittest.mock import patch

from backend.repositorios.facturas_mongodb import listar_aprobadas_con_items


class FakeCursor:
    def __init__(self, documents: list[dict[str, object]]) -> None:
        self.documents = documents
        self.sort_args = None

    def sort(self, args):
        self.sort_args = args
        return self

    def __iter__(self):
        return iter(self.documents)


class FakeCollection:
    def __init__(self, cursor: FakeCursor) -> None:
        self.cursor = cursor
        self.query = None
        self.projection = None

    def find(self, query, projection):
        self.query = query
        self.projection = projection
        return self.cursor


class ListApprovedInvoicesTests(unittest.TestCase):
    def test_lists_only_approved_invoice_items_in_latest_approval_order(self) -> None:
        cursor = FakeCursor(
            [{"_id": "invoice-1", "items": [{"precio_costo": 5000}]}]
        )
        collection = FakeCollection(cursor)
        with patch(
            "backend.repositorios.facturas_mongodb._recursos",
            return_value=(collection, object()),
        ):
            invoices = listar_aprobadas_con_items()

        self.assertEqual(collection.query, {"estado": "APROBADA"})
        self.assertEqual(collection.projection, {"items": 1})
        self.assertEqual(
            cursor.sort_args,
            [("fecha_aprobacion", -1), ("_id", -1)],
        )
        self.assertEqual(
            invoices,
            [
                {
                    "id": "invoice-1",
                    "items": [{"precio_costo": 5000}],
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
