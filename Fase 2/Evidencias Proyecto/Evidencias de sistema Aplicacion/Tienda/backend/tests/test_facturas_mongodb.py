from __future__ import annotations

import unittest
from typing import Any
from unittest.mock import patch

from bson import ObjectId
from gridfs.errors import NoFile

from backend.repositorios.facturas_mongodb import (
    ESTADO_APROBADA,
    ESTADO_ELIMINANDO,
    ESTADO_PENDIENTE,
    eliminar_factura_pendiente,
)


class FakeCollection:
    def __init__(self, document: dict[str, Any]) -> None:
        self.document = document

    def find_one_and_update(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
        return_document: object = None,
    ) -> dict[str, Any] | None:
        if (
            self.document["_id"] == query["_id"]
            and self.document["estado"] == query["estado"]
        ):
            self.document.update(update["$set"])
            return self.document.copy()
        return None

    def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        if (
            self.document["_id"] == query["_id"]
            and self.document["estado"] == query["estado"]
        ):
            return self.document.copy()
        return None

    def update_one(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
    ) -> None:
        if (
            self.document["_id"] == query["_id"]
            and self.document["estado"] == query["estado"]
        ):
            self.document.update(update["$set"])

    def delete_one(self, query: dict[str, Any]) -> Any:
        if (
            self.document["_id"] == query["_id"]
            and self.document["estado"] == query["estado"]
        ):
            self.document = {}
            return type("DeleteResult", (), {"deleted_count": 1})()
        return type("DeleteResult", (), {"deleted_count": 0})()


class FakeGridFS:
    def __init__(self, file_id: ObjectId) -> None:
        self.file_ids = {file_id}

    def delete(self, file_id: ObjectId) -> None:
        if file_id not in self.file_ids:
            raise NoFile("File not found")
        self.file_ids.remove(file_id)


class DeletePendingInvoiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.invoice_id = ObjectId()
        self.file_id = ObjectId()
        self.collection = FakeCollection(
            {
                "_id": self.invoice_id,
                "estado": ESTADO_PENDIENTE,
                "archivo_id": self.file_id,
            }
        )
        self.files = FakeGridFS(self.file_id)

    def test_deletes_pending_invoice_and_its_file(self) -> None:
        with patch(
            "backend.repositorios.facturas_mongodb._recursos",
            return_value=(self.collection, self.files),
        ):
            deleted = eliminar_factura_pendiente(str(self.invoice_id))

        self.assertTrue(deleted)
        self.assertEqual(self.collection.document, {})
        self.assertNotIn(self.file_id, self.files.file_ids)

    def test_refuses_to_delete_an_approved_invoice(self) -> None:
        self.collection.document["estado"] = ESTADO_APROBADA
        with patch(
            "backend.repositorios.facturas_mongodb._recursos",
            return_value=(self.collection, self.files),
        ):
            deleted = eliminar_factura_pendiente(str(self.invoice_id))

        self.assertFalse(deleted)
        self.assertEqual(self.collection.document["estado"], ESTADO_APROBADA)
        self.assertIn(self.file_id, self.files.file_ids)

    def test_retry_finishes_deletion_after_file_was_already_removed(self) -> None:
        self.collection.document["estado"] = ESTADO_ELIMINANDO
        self.files.file_ids.clear()
        with patch(
            "backend.repositorios.facturas_mongodb._recursos",
            return_value=(self.collection, self.files),
        ):
            deleted = eliminar_factura_pendiente(str(self.invoice_id))

        self.assertTrue(deleted)
        self.assertEqual(self.collection.document, {})

    def test_deletes_invoice_when_its_file_is_already_missing(self) -> None:
        self.files.file_ids.clear()
        with patch(
            "backend.repositorios.facturas_mongodb._recursos",
            return_value=(self.collection, self.files),
        ):
            deleted = eliminar_factura_pendiente(str(self.invoice_id))

        self.assertTrue(deleted)
        self.assertEqual(self.collection.document, {})


if __name__ == "__main__":
    unittest.main()
