from __future__ import annotations

import unittest
from decimal import Decimal
from unittest.mock import patch

from mysql.connector import IntegrityError

from backend.repositorios.ingresos_mercaderia import aplicar_factura_aprobada


class FakeConnection:
    def __init__(self) -> None:
        self.applied: set[str] = set()
        self.products = {
            "CAM-001": {
                "id_variante": 7,
                "id_producto": 3,
                "sku": "CAM-001",
                "codigo_proveedor": "CAM-001",
                "nombre": "Camiseta básica",
                "activo": 1,
                "id_marca": 1,
                "marca": "Girasol",
                "talla": "S",
                "color": "Blanco",
            }
        }
        self.brands = {"girasol": 1}
        self.new_products: dict[int, dict[str, object]] = {}
        self.pending_brands: dict[str, int] = {}
        self.pending_products: dict[int, dict[str, object]] = {}
        self.pending_variants: dict[int, dict[str, object]] = {}
        self.variants: dict[int, dict[str, object]] = {}
        self.next_brand_id = 2
        self.next_product_id = 4
        self.next_variant_id = 8
        self.stock = {7: 10}
        self.prices = {3: {"precio_venta": Decimal("100"), "precio_costo": None}}
        self.movements: list[tuple[int, int, str, int]] = []
        self.pending_invoices: set[str] = set()
        self.pending_stock: dict[int, int] = {}
        self.pending_prices: dict[int, tuple[Decimal, Decimal | None]] = {}
        self.pending_movements: list[tuple[int, int, str, int]] = []
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, **kwargs: object) -> FakeCursor:
        if kwargs.get("dictionary") is not True:
            raise AssertionError("Expected dictionary cursor")
        return FakeCursor(self)

    def commit(self) -> None:
        self.applied.update(self.pending_invoices)
        self.brands.update(
            {name.casefold(): brand_id for name, brand_id in self.pending_brands.items()}
        )
        self.new_products.update(self.pending_products)
        self.variants.update(self.pending_variants)
        for id_variante, cantidad in self.pending_stock.items():
            self.stock[id_variante] = self.stock.get(id_variante, 0) + cantidad
        for id_producto, (precio_venta, precio_costo) in self.pending_prices.items():
            self.prices.setdefault(
                id_producto,
                {"precio_venta": precio_venta, "precio_costo": None},
            )["precio_venta"] = precio_venta
            if precio_costo is not None:
                self.prices[id_producto]["precio_costo"] = precio_costo
        self.movements.extend(self.pending_movements)
        self._clear_pending()
        self.commits += 1

    def rollback(self) -> None:
        self._clear_pending()
        self.rollbacks += 1

    def start_transaction(self) -> None:
        pass

    def close(self) -> None:
        pass

    def _clear_pending(self) -> None:
        self.pending_invoices.clear()
        self.pending_stock.clear()
        self.pending_prices.clear()
        self.pending_movements.clear()
        self.pending_brands.clear()
        self.pending_products.clear()
        self.pending_variants.clear()


class FakeCursor:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection
        self.row: dict[str, object] | None = None
        self.lastrowid: int | None = None

    def execute(self, statement: str, params: tuple[object, ...] | None = None) -> None:
        sql = " ".join(statement.split())
        self.row = None
        self.lastrowid = None
        if sql.startswith("INSERT INTO ingreso_factura_aprobada"):
            factura_id = str(params[0])
            if factura_id in self.connection.applied:
                raise IntegrityError("Duplicate invoice")
            self.connection.pending_invoices.add(factura_id)
        elif sql.startswith("SELECT factura_id FROM ingreso_factura_aprobada"):
            factura_id = str(params[0])
            if factura_id in self.connection.applied:
                self.row = {"factura_id": factura_id}
        elif sql.startswith("SELECT id_variante FROM variante_producto"):
            self.row = next(
                (
                    {"id_variante": row["id_variante"]}
                    for row in self._variant_rows()
                    if str(row["sku"]).casefold() == str(params[0]).casefold()
                ),
                None,
            )
        elif sql.startswith("SELECT id_producto FROM producto WHERE LOWER(TRIM(codigo_base))"):
            self.row = next(
                (
                    {"id_producto": product_id}
                    for product_id, product in self._all_products().items()
                    if str(product["codigo_base"]).casefold()
                    == str(params[0]).casefold()
                ),
                None,
            )
        elif sql.startswith("SELECT p.id_producto, p.nombre, p.activo"):
            codigo_base = str(params[0]).casefold()
            brand_names = {
                brand_id: name
                for name, brand_id in self.connection.brands.items()
            }
            self.row = next(
                (
                    {
                        "id_producto": product_id,
                        "nombre": product["nombre"],
                        "activo": product.get("activo", 1),
                        "id_marca": product["id_marca"],
                        "codigo_base": product["codigo_base"],
                        "marca": brand_names.get(product["id_marca"], ""),
                    }
                    for product_id, product in self._all_products().items()
                    if str(product["codigo_base"]).casefold() == codigo_base
                ),
                None,
            )
        elif sql.startswith("SELECT vp.id_variante"):
            variants = self._variant_rows()
            if "COALESCE(NULLIF(TRIM(vp.codigo_proveedor)" in sql:
                code = str(params[0]).casefold()
                variants = [
                    row
                    for row in variants
                    if str(row.get("codigo_proveedor") or row["sku"]).casefold() == code
                ]
                if "LOWER(COALESCE(TRIM(vp.talla)" in sql:
                    size, color = str(params[1]).casefold(), str(params[2]).casefold()
                    variants = [
                        row
                        for row in variants
                        if str(row.get("talla") or "").casefold() == size
                        and str(row.get("color") or "").casefold() == color
                    ]
            elif "LOWER(TRIM(p.codigo_base))" in sql:
                code_base = str(params[0]).casefold()
                products = self._all_products()
                variants = [
                    row
                    for row in variants
                    if str(
                        products.get(int(row["id_producto"]), {}).get("codigo_base", "")
                    ).casefold()
                    == code_base
                ]
                if "LOWER(COALESCE(TRIM(vp.talla)" in sql:
                    size, color = str(params[1]).casefold(), str(params[2]).casefold()
                    variants = [
                        row
                        for row in variants
                        if str(row.get("talla") or "").casefold() == size
                        and str(row.get("color") or "").casefold() == color
                    ]
            else:
                sku = str(params[0]).casefold()
                variants = [
                    row for row in variants if str(row["sku"]).casefold() == sku
                ]
            self.row = variants[0] if variants else None
        elif sql.startswith("SELECT id_marca FROM marca"):
            brand_id = self.connection.brands.get(str(params[0]).casefold())
            if brand_id is None:
                brand_id = next(
                    (
                        value
                        for name, value in self.connection.pending_brands.items()
                        if name.casefold() == str(params[0]).casefold()
                    ),
                    None,
                )
            if brand_id is not None:
                self.row = {"id_marca": brand_id}
        elif sql.startswith("INSERT INTO marca"):
            self.lastrowid = self.connection.next_brand_id
            self.connection.next_brand_id += 1
            self.connection.pending_brands[str(params[0])] = self.lastrowid
        elif sql.startswith("INSERT INTO producto"):
            self.lastrowid = self.connection.next_product_id
            self.connection.next_product_id += 1
            self.connection.pending_products[self.lastrowid] = {
                "id_marca": int(params[0]),
                "codigo_base": str(params[1]),
                "nombre": str(params[2]),
            }
        elif sql.startswith("INSERT INTO variante_producto"):
            self.lastrowid = self.connection.next_variant_id
            self.connection.next_variant_id += 1
            self.connection.pending_stock[self.lastrowid] = int(params[5])
            self.connection.pending_variants[self.lastrowid] = {
                "id_producto": int(params[0]),
                "sku": str(params[1]),
                "codigo_proveedor": params[2],
                "talla": params[3],
                "color": params[4],
            }
        elif sql.startswith("UPDATE variante_producto"):
            cantidad, _codigo_proveedor, id_variante = (
                int(params[0]),
                params[1],
                int(params[2]),
            )
            self.connection.pending_stock[id_variante] = (
                self.connection.pending_stock.get(id_variante, 0) + cantidad
            )
        elif sql.startswith("INSERT INTO movimiento_stock"):
            id_variante, cantidad, referencia, id_usuario = params
            self.connection.pending_movements.append(
                (int(id_variante), int(cantidad), str(referencia), int(id_usuario))
            )
        elif sql.startswith("UPDATE producto"):
            precio_venta, precio_costo, id_producto = params
            self.connection.pending_prices[int(id_producto)] = (
                precio_venta,
                precio_costo,
            )

    def fetchone(self) -> dict[str, object] | None:
        return self.row

    def _all_products(self) -> dict[int, dict[str, object]]:
        return {
            **self.connection.new_products,
            **self.connection.pending_products,
            3: {
                "id_marca": 1,
                "codigo_base": "CAM-001",
                "nombre": "Camiseta básica",
            },
        }

    def _variant_rows(self) -> list[dict[str, object]]:
        rows = list(self.connection.products.values())
        variants = {
            **self.connection.variants,
            **self.connection.pending_variants,
        }
        products = self._all_products()
        brand_names = {
            brand_id: name
            for name, brand_id in {
                **self.connection.brands,
                **{
                    name.casefold(): brand_id
                    for name, brand_id in self.connection.pending_brands.items()
                },
            }.items()
        }
        for id_variante, variant in variants.items():
            product = products.get(int(variant["id_producto"]), {})
            row = {
                "id_variante": id_variante,
                "sku": variant["sku"],
                "codigo_proveedor": variant.get("codigo_proveedor"),
                "talla": variant.get("talla"),
                "color": variant.get("color"),
                "id_producto": variant["id_producto"],
                "nombre": product.get("nombre", ""),
                "activo": 1,
                "id_marca": product.get("id_marca", 1),
                "marca": brand_names.get(int(product.get("id_marca", 1)), "Girasol"),
            }
            rows.append(row)
        return rows

    def close(self) -> None:
        pass


class ApplyApprovedInvoiceTests(unittest.TestCase):
    def test_combines_duplicate_skus_and_records_stock_movement(self) -> None:
        connection = FakeConnection()
        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            result = aplicar_factura_aprobada(
                "a" * 24,
                [
                    {"sku": "CAM-001", "cantidad": 2, "precio_venta": 1200, "precio_costo": 600},
                    {"sku": "CAM-001", "cantidad": 3, "precio_venta": 1200, "precio_costo": 600},
                ],
                5,
            )

        self.assertEqual(connection.stock[7], 15)
        self.assertEqual(connection.movements, [(7, 5, f"Factura {'a' * 24}", 5)])
        self.assertEqual(connection.prices[3]["precio_venta"], Decimal("1200"))
        self.assertEqual(connection.prices[3]["precio_costo"], Decimal("600"))
        self.assertEqual(result["items"][0]["cantidad"], 5)
        self.assertEqual(connection.commits, 2)

    def test_repeated_approval_does_not_add_stock_twice(self) -> None:
        connection = FakeConnection()
        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            aplicar_factura_aprobada(
                "b" * 24,
                [{"sku": "CAM-001", "cantidad": 4, "precio_venta": 1200}],
                5,
            )
            result = aplicar_factura_aprobada(
                "b" * 24,
                [{"sku": "CAM-001", "cantidad": 4, "precio_venta": 1200}],
                5,
            )

        self.assertEqual(connection.stock[7], 14)
        self.assertEqual(len(connection.movements), 1)
        self.assertTrue(result["ya_aplicada"])

    def test_unknown_sku_rolls_back_the_entire_invoice(self) -> None:
        connection = FakeConnection()
        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            with self.assertRaisesRegex(ValueError, "producto nuevo NO-EXISTE necesita un nombre"):
                aplicar_factura_aprobada(
                    "c" * 24,
                    [{"sku": "NO-EXISTE", "cantidad": 4, "precio_venta": 1200}],
                    5,
                )

        self.assertEqual(connection.stock[7], 10)
        self.assertFalse(connection.applied)
        self.assertEqual(connection.rollbacks, 1)

    def test_new_invoice_products_are_created_with_existing_or_new_brands(self) -> None:
        connection = FakeConnection()
        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            result = aplicar_factura_aprobada(
                "e" * 24,
                [
                    {
                        "sku": "NEW-001",
                        "nombre": "Vestido nuevo",
                        "marca": "Girasol",
                        "cantidad": 3,
                        "precio_venta": 1200,
                        "precio_costo": 600,
                    },
                    {
                        "sku": "NEW-002",
                        "nombre": "Blusa nueva",
                        "marca": "Nueva marca",
                        "cantidad": 2,
                        "precio_venta": 1500,
                    },
                ],
                5,
            )

        self.assertEqual(connection.stock[8], 3)
        self.assertEqual(connection.stock[9], 2)
        self.assertEqual(connection.new_products[4]["id_marca"], 1)
        self.assertEqual(connection.new_products[5]["id_marca"], 2)
        self.assertEqual(connection.brands["nueva marca"], 2)
        self.assertEqual(
            connection.movements,
            [
                (8, 3, f"Factura {'e' * 24}", 5),
                (9, 2, f"Factura {'e' * 24}", 5),
            ],
        )
        self.assertEqual(len(result["items"]), 2)

    def test_invoice_can_add_sizes_as_variants_of_one_product(self) -> None:
        connection = FakeConnection()
        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            aplicar_factura_aprobada(
                "f" * 24,
                [
                    {
                        "sku": "BLUSA-S",
                        "grupo_producto": "blusa-grupo",
                        "nombre": "Blusa de lino",
                        "marca": "Nueva",
                        "talla": "S",
                        "cantidad": 2,
                        "precio_venta": 2000,
                    },
                    {
                        "sku": "BLUSA-M",
                        "grupo_producto": "blusa-grupo",
                        "nombre": "Blusa de lino",
                        "marca": "Nueva",
                        "talla": "M",
                        "cantidad": 4,
                        "precio_venta": 2000,
                    },
                    {
                        "sku": "BLUSA-L",
                        "grupo_producto": "blusa-grupo",
                        "nombre": "Blusa de lino",
                        "marca": "Nueva",
                        "talla": "L",
                        "cantidad": 1,
                        "precio_venta": 2000,
                    },
                ],
                5,
            )

        self.assertEqual(len(connection.new_products), 1)
        self.assertEqual(
            {
                variant["sku"]: (variant["id_producto"], variant["talla"])
                for variant in connection.variants.values()
            },
            {
                "BLUSA-S": (4, "S"),
                "BLUSA-M": (4, "M"),
                "BLUSA-L": (4, "L"),
            },
        )
        self.assertEqual(
            [connection.stock[variant_id] for variant_id in (8, 9, 10)],
            [2, 4, 1],
        )

    def test_invoice_can_add_a_new_size_to_an_existing_product(self) -> None:
        connection = FakeConnection()
        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            aplicar_factura_aprobada(
                "g" * 24,
                [
                    {
                        "sku": "CAM-001",
                        "grupo_producto": "camisa-grupo",
                        "nombre": "Camiseta básica",
                        "marca": "Girasol",
                        "talla": "S",
                        "color": "Blanco",
                        "cantidad": 2,
                        "precio_venta": 1200,
                    },
                    {
                        "sku": "CAM-001-L",
                        "grupo_producto": "camisa-grupo",
                        "nombre": "Camiseta básica",
                        "marca": "Girasol",
                        "talla": "L",
                        "cantidad": 3,
                        "precio_venta": 1200,
                    },
                ],
                5,
            )

        self.assertEqual(connection.stock[7], 12)
        self.assertEqual(connection.stock[8], 3)
        self.assertEqual(connection.new_products, {})
        self.assertEqual(
            connection.variants[8],
            {
                "id_producto": 3,
                "sku": "CAM-001-L",
                "codigo_proveedor": "CAM-001-L",
                "talla": "L",
                "color": None,
            },
        )

    def test_invoice_code_base_adds_variant_to_existing_product(self) -> None:
        connection = FakeConnection()
        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            aplicar_factura_aprobada(
                "k" * 24,
                [
                    {
                        "sku": "",
                        "codigo_proveedor": "PROV-999",
                        "codigo_base": "CAM-001",
                        "grupo_producto": "camisa-grupo",
                        "nombre": "Camiseta básica",
                        "marca": "Girasol",
                        "talla": "M",
                        "color": "Negro",
                        "cantidad": 2,
                        "precio_venta": 1200,
                    }
                ],
                5,
            )

        self.assertEqual(connection.new_products, {})
        self.assertEqual(
            connection.variants[8],
            {
                "id_producto": 3,
                "sku": "CAM-001-NE-M",
                "codigo_proveedor": "PROV-999",
                "talla": "M",
                "color": "Negro",
            },
        )
        self.assertEqual(connection.stock[8], 2)

    def test_each_invoice_line_uses_its_own_base_code(self) -> None:
        connection = FakeConnection()
        connection.new_products[4] = {
            "id_marca": 2,
            "codigo_base": "JEA-001",
            "nombre": "Jeans clásico",
        }
        connection.brands["urbana"] = 2
        connection.next_product_id = 5

        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            aplicar_factura_aprobada(
                "m" * 24,
                [
                    {
                        "sku": "",
                        "codigo_proveedor": "3101",
                        "codigo_base": "POL-001",
                        "grupo_producto": "poleron-grupo",
                        "nombre": "Poleron con capucha",
                        "marca": "Girasol",
                        "cantidad": 2,
                        "precio_venta": 2000,
                    },
                    {
                        "sku": "",
                        "codigo_proveedor": "3102",
                        "codigo_base": "JEA-001",
                        "grupo_producto": "jeans-grupo",
                        "nombre": "Jeans clásico",
                        "marca": "Urbana",
                        "cantidad": 1,
                        "precio_venta": 2500,
                    },
                ],
                5,
            )

        self.assertEqual(connection.new_products[5]["codigo_base"], "POL-001")
        self.assertEqual(connection.new_products[5]["id_marca"], 1)
        self.assertEqual(connection.variants[8]["id_producto"], 5)
        self.assertEqual(connection.variants[9]["id_producto"], 4)

    def test_invoice_code_base_reuses_product_without_variants(self) -> None:
        connection = FakeConnection()
        connection.new_products[4] = {
            "id_marca": 2,
            "codigo_base": "POL-MAN.01",
            "nombre": "Polera manga corta",
        }
        connection.brands["andes"] = 2
        connection.next_product_id = 5
        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            aplicar_factura_aprobada(
                "l" * 24,
                [
                    {
                        "sku": "",
                        "codigo_proveedor": "PROV-991",
                        "codigo_base": "POL-MAN.01",
                        "grupo_producto": "polera-grupo",
                        "nombre": "Polera manga corta",
                        "marca": "Andes",
                        "talla": "S",
                        "color": "Rosa",
                        "cantidad": 2,
                        "precio_venta": 1500,
                    }
                ],
                5,
            )

        self.assertEqual(connection.new_products[4]["codigo_base"], "POL-MAN.01")
        self.assertEqual(
            connection.variants[8],
            {
                "id_producto": 4,
                "sku": "POL-MAN-01-RO-S",
                "codigo_proveedor": "PROV-991",
                "talla": "S",
                "color": "Rosa",
            },
        )

    def test_same_supplier_code_creates_distinct_variant_skus(self) -> None:
        connection = FakeConnection()
        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            result = aplicar_factura_aprobada(
                "h" * 24,
                [
                    {
                        "sku": "",
                        "codigo_proveedor": "4101",
                        "codigo_base": "CAM-003",
                        "grupo_producto": "chaqueta-grupo",
                        "nombre": "Chaqueta denim",
                        "marca": "Andes",
                        "talla": "S",
                        "color": "Blanco",
                        "cantidad": 2,
                        "precio_venta": 2000,
                    },
                    {
                        "sku": "",
                        "codigo_proveedor": "4101",
                        "codigo_base": "CAM-003",
                        "grupo_producto": "chaqueta-grupo",
                        "nombre": "Chaqueta denim",
                        "marca": "Andes",
                        "talla": "M",
                        "color": "Negro",
                        "cantidad": 3,
                        "precio_venta": 2000,
                    },
                ],
                5,
            )

        variants = list(connection.variants.values())
        self.assertEqual(len(connection.new_products), 1)
        self.assertEqual(connection.new_products[4]["codigo_base"], "CAM-003")
        self.assertEqual(len(variants), 2)
        self.assertEqual({variant["codigo_proveedor"] for variant in variants}, {"4101"})
        self.assertEqual({variant["id_producto"] for variant in variants}, {4})
        self.assertEqual(
            {(variant["talla"], variant["color"]) for variant in variants},
            {("S", "Blanco"), ("M", "Negro")},
        )
        self.assertEqual(
            {variant["sku"] for variant in variants},
            {"CAM-003-BL-S", "CAM-003-NE-M"},
        )
        self.assertEqual([item["cantidad"] for item in result["items"]], [2, 3])

    def test_receiving_same_supplier_sku_again_updates_matching_size(self) -> None:
        connection = FakeConnection()
        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            aplicar_factura_aprobada(
                "i" * 24,
                [
                    {
                        "sku": "",
                        "codigo_proveedor": "4101",
                        "grupo_producto": "chaqueta-grupo",
                        "nombre": "Chaqueta denim",
                        "marca": "Andes",
                        "talla": "S",
                        "color": "Blanco",
                        "cantidad": 2,
                        "precio_venta": 2000,
                    },
                    {
                        "sku": "",
                        "codigo_proveedor": "4101",
                        "grupo_producto": "chaqueta-grupo",
                        "nombre": "Chaqueta denim",
                        "marca": "Andes",
                        "talla": "M",
                        "color": "Negro",
                        "cantidad": 3,
                        "precio_venta": 2000,
                    },
                ],
                5,
            )
            result = aplicar_factura_aprobada(
                "j" * 24,
                [
                    {
                        "sku": "",
                        "codigo_proveedor": "4101",
                        "grupo_producto": "chaqueta-recibo",
                        "nombre": "Chaqueta denim",
                        "marca": "Andes",
                        "talla": "M",
                        "color": "Negro",
                        "cantidad": 4,
                        "precio_venta": 2000,
                    }
                ],
                5,
            )

        self.assertEqual(connection.stock[9], 7)
        self.assertEqual(len(connection.variants), 2)
        self.assertEqual(result["items"][0]["codigo_proveedor"], "4101")

    def test_inactive_product_cannot_receive_invoice_stock(self) -> None:
        connection = FakeConnection()
        connection.products["CAM-001"]["activo"] = 0
        with patch(
            "backend.repositorios.ingresos_mercaderia.conectar_mariadb",
            return_value=connection,
        ):
            with self.assertRaisesRegex(LookupError, "está inactivo"):
                aplicar_factura_aprobada(
                    "d" * 24,
                    [{"sku": "CAM-001", "cantidad": 4, "precio_venta": 1200}],
                    5,
                )

        self.assertEqual(connection.stock[7], 10)
        self.assertFalse(connection.applied)
        self.assertEqual(connection.rollbacks, 1)


if __name__ == "__main__":
    unittest.main()
