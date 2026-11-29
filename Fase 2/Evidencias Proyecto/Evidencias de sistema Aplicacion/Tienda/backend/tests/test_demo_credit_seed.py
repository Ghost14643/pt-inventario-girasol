from __future__ import annotations

import unittest
from decimal import Decimal

from backend.seed_demo_credit_sales import _elegir_producto, _rut_dv


class DemoCreditSeedTests(unittest.TestCase):
    def test_demo_ruts_have_valid_check_digits(self) -> None:
        self.assertEqual(_rut_dv(10_999_999), "7")
        self.assertEqual(_rut_dv(11_000_001), "4")

    def test_chooses_in_stock_product_within_credit_limit(self) -> None:
        products = [
            {
                "id_variante": 1,
                "sku": "DEMO-A",
                "stock_actual": 1,
                "precio_venta": Decimal("150000"),
                "costo_adquisicion": Decimal("70000"),
            },
            {
                "id_variante": 2,
                "sku": "DEMO-B",
                "stock_actual": 2,
                "precio_venta": Decimal("70000"),
                "costo_adquisicion": Decimal("25000"),
            },
        ]

        product, subtotal, pie = _elegir_producto(products, 50_000, {})

        self.assertEqual(product["sku"], "DEMO-B")
        self.assertEqual(subtotal, 70_000)
        self.assertEqual(pie, 28_000)

    def test_does_not_overreserve_stock_for_demo_sales(self) -> None:
        products = [
            {
                "id_variante": 1,
                "sku": "DEMO-A",
                "stock_actual": 1,
                "precio_venta": Decimal("70000"),
                "costo_adquisicion": Decimal("25000"),
            }
        ]
        reserved: dict[int, int] = {}

        _elegir_producto(products, 50_000, reserved)
        with self.assertRaisesRegex(RuntimeError, "No hay una variante activa"):
            _elegir_producto(products, 50_000, reserved)


if __name__ == "__main__":
    unittest.main()
