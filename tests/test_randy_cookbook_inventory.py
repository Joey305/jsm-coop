import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from deploy.randy_jsmcoop import cookbook_inventory as inventory


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'cookbooks.sqlite3'
        inventory.initialize(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_price_and_reinitialization_preserves_allocations(self):
        result = inventory.reserve(self.path, 1, 1)
        self.assertEqual((result['subtotal_cents'], result['shipping_cents'], result['total_cents']), (7400, 795, 8195))
        inventory.initialize(self.path)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM cookbook_reservations').fetchone()[0], 1)
        self.assertEqual(inventory.reserve(self.path, 0, 2)['shipping_cents'], 0)

    def test_concurrent_reservations_cannot_oversell(self):
        def attempt(_):
            try:
                inventory.reserve(self.path, 0, 1)
                return True
            except inventory.InventoryError:
                return False
        with ThreadPoolExecutor(max_workers=26) as pool:
            self.assertEqual(sum(pool.map(attempt, range(26))), 25)

    def test_bad_inputs_and_analytics_database_are_rejected(self):
        for quantity in (True, -1, 101):
            with self.assertRaises(ValueError):
                inventory.reserve(self.path, quantity, 0)
        with self.assertRaises(ValueError):
            inventory.initialize(Path(self.tmp.name) / 'jsm_analytics.sqlite3')


if __name__ == '__main__':
    unittest.main()
