import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from deploy.randy_commerce.init_production_staging import initialize
from deploy.randy_jsmcoop import commerce_store
import preorder_store as store

CUSTOMER = {'name':'Test', 'email':'test@example.test', 'address':{'line1':'1 Test St','city':'Miami','state':'FL','postal_code':'33101','country':'US'}}


class ProductionControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name) / 'prod'
        initialize(self.base)
        self.path = str(self.base/'data'/'commerce.sqlite3')

    def tearDown(self): self.temp.cleanup()

    def test_unreviewed_jurisdiction_fails_before_reservation(self):
        with self.assertRaises(commerce_store.Conflict): commerce_store.reserve(self.path, {'paperback':1}, CUSTOMER)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM orders').fetchone()[0], 0)
            db.execute("INSERT INTO jurisdiction_reviews VALUES ('FL','collect_florida','test review','2026-12-01')")
        order = commerce_store.reserve(self.path, {'paperback':1}, CUSTOMER)
        self.assertEqual(order['subtotal_cents'], 3299)

    def test_controlled_reservation_is_single_and_survives_cancellation(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO jurisdiction_reviews VALUES ('FL','collect_florida','test review','2026-12-01')")
        with self.assertRaises(commerce_store.Conflict):
            commerce_store.reserve(self.path, {'paperback': 2}, CUSTOMER, controlled=True)
        order = commerce_store.reserve(self.path, {'paperback': 1}, CUSTOMER, controlled=True)
        store.cancel_unissued(self.path, order['id'])
        with self.assertRaises(commerce_store.Conflict):
            commerce_store.reserve(self.path, {'paperback': 1}, CUSTOMER, controlled=True)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM controlled_purchase_slot').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM orders').fetchone()[0], 1)

    def test_controlled_reservation_is_atomic_between_simultaneous_requests(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO jurisdiction_reviews VALUES ('FL','collect_florida','test review','2026-12-01')")
        def reserve(_):
            try:
                commerce_store.reserve(self.path, {'paperback': 1}, CUSTOMER, controlled=True)
                return 'reserved'
            except commerce_store.Conflict:
                return 'blocked'
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(list(pool.map(reserve, range(2))), ['reserved', 'blocked'])

    def test_external_sales_count_against_campaign_and_cannot_be_removed(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO jurisdiction_reviews VALUES ('FL','collect_florida','test review','2026-12-01')")
        store.record_external_sale(self.path,'cookbook_external','unique-1','FL',440000,1,'2026-01-01',True,100,25)
        with self.assertRaises(commerce_store.Conflict): commerce_store.reserve(self.path, {'paperback':1}, CUSTOMER)
        self.assertEqual(store.inventory(self.path)['paperback']['remaining'], 0)
        with self.assertRaises(store.InventoryError): store.set_limits(self.path, 101, 25, 0, 0)
        with sqlite3.connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError): db.execute('DELETE FROM external_sales')
            with self.assertRaises(sqlite3.IntegrityError): db.execute('UPDATE external_sales SET merchandise_cents=0')
        with self.assertRaises(sqlite3.IntegrityError):
            store.record_external_sale(self.path,'cookbook_external','unique-1','FL',1,1,'2026-01-01',True,1,0)

    def test_review_history_is_audited_and_state_specific(self):
        with self.assertRaises(ValueError): store.record_jurisdiction_review(self.path, 'FL', 'no_collection', 'invalid')
        store.record_jurisdiction_review(self.path, 'FL', 'collect_florida', 'Reviewed by accountant')
        store.record_jurisdiction_review(self.path, 'FL', 'hold', 'Pending updated review')
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM jurisdiction_review_history').fetchone()[0], 2)
            with self.assertRaises(sqlite3.IntegrityError): db.execute('DELETE FROM jurisdiction_review_history')
        with self.assertRaises(commerce_store.Conflict): commerce_store.reserve(self.path, {'paperback':1}, CUSTOMER)

    def test_refunded_orders_remain_in_state_totals(self):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO jurisdiction_reviews VALUES ('FL','collect_florida','test review','2026-12-01')")
        order=commerce_store.reserve(self.path, {'paperback':1}, CUSTOMER)
        with sqlite3.connect(self.path) as db: db.execute("UPDATE orders SET status='refunded' WHERE id=?", (order['id'],))
        store.record_external_sale(self.path,'signed_book','sale-1','FL',1500,1,'2026-01-01')
        self.assertEqual(store.state_sales_report(self.path), [{'state':'FL','merchandise_cents':4799,'transactions':2}])

if __name__ == '__main__': unittest.main()
