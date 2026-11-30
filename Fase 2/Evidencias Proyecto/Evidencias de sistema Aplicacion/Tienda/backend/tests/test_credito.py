from __future__ import annotations

import unittest

from backend.logica.credito import _tipo_clienta, _tope_clienta


class ClientCreditLimitTests(unittest.TestCase):
    def test_rut_below_eleven_million_is_legacy(self) -> None:
        self.assertEqual(_tipo_clienta(10_999_999), "Antigua")
        self.assertEqual(_tipo_clienta(11_000_000), "Nueva")

    def test_legacy_clients_receive_the_agreed_cap(self) -> None:
        self.assertEqual(_tope_clienta(10_000_000, "Inicial", 100_000), 500_000)
        self.assertEqual(_tope_clienta(10_000_000, "Inicial", 200_000), 500_000)

    def test_new_client_is_capped_at_one_hundred_thousand(self) -> None:
        self.assertEqual(_tope_clienta(11_000_000, "Inicial", 100_000), 50_000)
        self.assertEqual(_tope_clienta(11_000_000, "VIP", 100_000), 100_000)
        self.assertEqual(_tope_clienta(11_000_000, "VIP", 30_000), 30_000)


if __name__ == "__main__":
    unittest.main()
