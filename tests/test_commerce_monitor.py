import sqlite3
import tempfile
import unittest
from pathlib import Path

from deploy.randy_commerce.monitor import database_issues


class MonitorTest(unittest.TestCase):
    def test_uncertain_financial_and_email_states_are_reported_without_details(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'test.sqlite3')
            with sqlite3.connect(path) as db:
                db.executescript("""
                    CREATE TABLE orders(status TEXT);
                    CREATE TABLE refunds(status TEXT);
                    CREATE TABLE refund_adjustments(status TEXT);
                    CREATE TABLE notifications(status TEXT);
                    INSERT INTO orders VALUES ('payment_uncertain');
                    INSERT INTO refund_adjustments VALUES ('uncertain');
                    INSERT INTO notifications VALUES ('uncertain');
                """)
            issues, pending = database_issues(path)
            self.assertEqual(set(issues), {'payment requires reconciliation', 'refund requires reconciliation', 'notification requires review'})
            self.assertEqual(pending, 1)

    def test_missing_database_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(sqlite3.OperationalError):
                database_issues(str(Path(tmp) / 'missing.sqlite3'))
