import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from datetime import date
from pathlib import Path
from unittest.mock import patch

from deploy.randy_commerce.init_production_staging import initialize
from deploy.randy_commerce.nexus_monitor import snapshot, windows
from deploy.randy_commerce import monitor


class NexusMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        base=Path(self.temp.name)/'prod'; initialize(base)
        self.path=str(base/'data'/'commerce.sqlite3')

    def tearDown(self): self.temp.cleanup()

    def sale(self,state,cents,count,day):
        with sqlite3.connect(self.path) as db:
            db.execute('''INSERT INTO external_sales(source,external_ref,state,merchandise_cents,transaction_count,cookbook_campaign,paperback_units,hardcover_units,sale_date,created_at)
                VALUES('other_direct',?,?,?, ?,0,0,0,?,?)''',('test-'+state,state,cents,count,day,day))

    def test_state_logic_and_review_log(self):
        today=date(2026,12,16)
        self.sale('CA',100,1000,'2026-05-01')  # sales-only ignores count
        self.sale('AR',100,160,'2026-05-01')  # OR reaches 80% by count
        self.sale('CT',8000000,159,'2026-05-01')  # AND requires both
        self.sale('NY',47500000,95,'2026-05-01')  # AND reaches 95% on both
        self.sale('TX',40000000,1000,'2026-05-01')  # sales-only reaches 80%
        self.sale('AK',8000000,1,'2026-05-01')  # local tax warning; never pause
        rows={r['state']:r for r in snapshot(self.path,today,record=True)}
        self.assertEqual(rows['CA']['level'],0)
        self.assertEqual(rows['AR']['level'],80)
        self.assertEqual(rows['CT']['level'],0)
        self.assertEqual(rows['NY']['level'],95)
        self.assertEqual(rows['TX']['level'],80)
        self.assertFalse({'DE','MT','NH','OR','FL'} & set(rows))
        self.assertFalse(rows['AK']['can_pause'])
        self.assertEqual(rows['AK']['level'],80)
        snapshot(self.path,today,record=True)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM nexus_notices WHERE state='NY' AND level=95").fetchone()[0],1)

    def test_lookback_boundaries(self):
        today=date(2026,12,16)
        self.assertEqual(windows('CT','12m_ending_sep_30',today),[(date(2025,10,1),date(2026,9,30))])
        self.assertEqual(windows('NY','prior_4_quarters',today),[(date(2025,12,1),date(2026,11,30))])
        self.assertEqual(windows('IL','prior_12m_quarterly',today),[(date(2025,10,1),date(2026,9,30))])
        self.assertEqual(windows('TX','prior_12m',today),[(date(2025,12,17),today)])

    def test_monitor_reports_threshold_warning_and_review(self):
        self.sale('AR',1,160,'2026-05-01')
        self.sale('NY',47500000,95,'2026-05-01')
        with patch.dict('os.environ',{'JSM_COMMERCE_DB_PATH':self.path}), \
             patch.object(monitor,'health_ok',return_value=True), \
             patch.object(monitor.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='')), \
             patch.object(monitor.shutil,'disk_usage',return_value=SimpleNamespace(free=10**12,total=10**12)):
            issues=monitor.check()
        self.assertIn('AR sales threshold warning (80%)',issues)
        self.assertIn('NY sales threshold review notice (95%)',issues)


if __name__ == '__main__': unittest.main()
