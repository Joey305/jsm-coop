import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from flask import Flask
from deploy.randy_jsmcoop import commerce_store as store
from deploy.randy_jsmcoop.commerce_routes import create_blueprint

CUSTOMER = {'name':'Test Buyer', 'email':'buyer@example.test', 'address':{'line1':'1 Main St','city':'Tampa','state':'FL','postal_code':'33602','country':'US'}}

class CommerceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'jsm_commerce.sqlite3'
        store.initialize(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_atomic_reservations(self):
        def buy(_):
            try:
                store.reserve(self.path, {'hardcover':1}, CUSTOMER)
                return True
            except store.Conflict:
                return False
        with ThreadPoolExecutor(max_workers=26) as pool:
            self.assertEqual(sum(pool.map(buy, range(26))), 25)

    def test_snapshots_restart_expiration_and_uncertain_payment(self):
        now = datetime.now(timezone.utc)
        order = store.reserve(self.path, {'paperback':1, 'hardcover':1}, CUSTOMER, now)
        self.assertEqual((order['subtotal_cents'], order['shipping_cents'], order['total_cents']), (7798, 0, None))
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE orders SET status='payment_uncertain' WHERE id=?", (order['id'],))
            db.execute("UPDATE variants SET price_cents=9999, capacity=1, purchase_type='retail' WHERE sku='paperback'")
        store.initialize(self.path)
        with self.assertRaises(store.Conflict):
            store.reserve(self.path, {'paperback':1}, CUSTOMER, now + timedelta(hours=1))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT unit_cents,purchase_type FROM order_items WHERE order_id=? AND sku='paperback'", (order['id'],)).fetchone(), (3299, 'preorder'))
        old = store.reserve(self.path, {'hardcover':24}, CUSTOMER, now)
        store.reserve(self.path, {'hardcover':24}, CUSTOMER, now + timedelta(hours=1))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT status FROM orders WHERE id=?', (old['id'],)).fetchone()[0], 'cancelled')

    def test_authenticated_api(self):
        app = Flask(__name__)
        app.register_blueprint(create_blueprint())
        client = app.test_client()
        with patch.dict(os.environ, {'JSM_COMMERCE_DB_PATH':str(self.path), 'JSM_COMMERCE_API_TOKEN':'secret'}):
            self.assertEqual(client.get('/jsm-coop/commerce/catalog').status_code, 401)
            headers = {'Authorization':'Bearer secret'}
            self.assertEqual(client.get('/jsm-coop/commerce/catalog', headers=headers).status_code, 200)
            response = client.post('/jsm-coop/commerce/orders', headers=headers, json={'items':{'paperback':1},'customer':CUSTOMER})
            self.assertEqual(response.status_code, 201)
            self.assertIsNone(response.json['order']['total_cents'])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM orders').fetchone()[0], 1)

    def test_analytics_database_rejected(self):
        with self.assertRaises(ValueError):
            store.initialize(self.path.parent / 'jsm_analytics.sqlite3')

if __name__ == '__main__':
    unittest.main()
