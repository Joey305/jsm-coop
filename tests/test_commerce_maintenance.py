import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from commerce_maintenance import backup,expire_pending
from deploy.randy_jsmcoop import commerce_store as store

CUSTOMER={'name':'Buyer','email':'buyer@example.test','address':{'line1':'1 Main','city':'Miami','state':'FL','postal_code':'33101','country':'US'}}

class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.db=Path(self.tmp.name)/'commerce.sqlite3'; store.initialize(self.db)
    def test_expiration_preserves_uncertain_and_capture_in_progress(self):
        earlier=datetime.now(timezone.utc)-timedelta(hours=2)
        one=store.reserve(self.db,{'paperback':1},CUSTOMER,earlier)
        two=store.reserve(self.db,{'paperback':1},CUSTOMER,earlier)
        # The second reservation expires the first; create two retained states directly.
        three=store.reserve(self.db,{'paperback':1},CUSTOMER)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE orders SET status='payment_uncertain' WHERE id=?",(one['id'],))
            db.execute("UPDATE orders SET status='capture_in_progress' WHERE id=?",(two['id'],))
            db.execute("UPDATE orders SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?",(three['id'],))
        self.assertEqual(expire_pending(self.db),1)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(set(r[0] for r in db.execute('SELECT status FROM orders')),{'payment_uncertain','capture_in_progress','cancelled'})
    def test_online_backup_is_consistent_and_refuses_overwrite(self):
        result=store.reserve(self.db,{'paperback':1},CUSTOMER)
        out=Path(self.tmp.name)/'backup.sqlite3'; backup(self.db,out)
        with sqlite3.connect(out) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertEqual(db.execute('SELECT id FROM orders').fetchone()[0],result['id'])
        self.assertEqual(out.stat().st_mode & 0o777,0o600)
        with self.assertRaises(ValueError): backup(self.db,out)
