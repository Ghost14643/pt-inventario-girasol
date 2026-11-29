from __future__ import annotations

import unittest
from unittest.mock import patch

import server
from backend.logica.ventas import registrar_venta


class CreateSaleIdentityTests(unittest.TestCase):
    def test_sale_uses_authenticated_user_id_instead_of_client_rut(self) -> None:
        payload = server.SaleRequest(
            subtotal=24990,
            productos=[
                {
                    "sku": "DEMO-SKU",
                    "nombre": "Prenda de prueba",
                    "cantidad": 1,
                    "precio": 24990,
                }
            ],
            metodo_pago="efectivo",
            rut_empleado="stale-ui-value",
        )
        session = {"id_usuario": 42, "rut": "stale-session-value"}

        with patch("server.ventas.registrar_venta", return_value={"id": 7}) as register:
            result = server.create_sale(payload, session)

        self.assertEqual(result, {"ok": True, "sale": {"id": 7}})
        self.assertEqual(register.call_args.kwargs["id_usuario"], 42)
        self.assertNotIn("rut_empleado", register.call_args.kwargs)

    def test_sale_logic_accepts_authenticated_user_without_legacy_employee_rut(self) -> None:
        with self.assertRaisesRegex(
            ValueError,
            "Todos los productos deben tener identificador o SKU",
        ):
            registrar_venta(
                subtotal=0,
                productos=[{}],
                descuento_total=0,
                metodo_pago="efectivo",
                id_usuario=42,
            )


if __name__ == "__main__":
    unittest.main()
