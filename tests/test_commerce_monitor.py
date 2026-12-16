import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from deploy.randy_commerce.monitor import database_issues, health_ok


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

    def test_health_retry_tolerates_a_starting_worker_but_reports_persistent_failure(self):
        response = MagicMock()
        response.__enter__.return_value.status = 200
        with patch('deploy.randy_commerce.monitor.urllib.request.urlopen', side_effect=[OSError(), response]), patch('deploy.randy_commerce.monitor.time.sleep'):
            self.assertTrue(health_ok())
        with patch('deploy.randy_commerce.monitor.urllib.request.urlopen', side_effect=OSError()), patch('deploy.randy_commerce.monitor.time.sleep'):
            self.assertFalse(health_ok())
