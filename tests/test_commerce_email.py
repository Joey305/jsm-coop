import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import commerce_email as email
import preorder_store as store


class EmailTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / 'commerce.sqlite3')
        store.initialize(self.path)
        customer = {'name':'Test Buyer', 'email':'fake@buyer.test', 'address':{'line1':'1 Test St','city':'Miami','state':'FL','postal_code':'33101','country':'US'}}
        order = store.create_reservation(self.path, 1, 0, customer)
        self.id = order['id']
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE orders SET status='capture_in_progress',tax_cents=287,total_cents=4381 WHERE id=?", (self.id,))
            db.execute("INSERT INTO payments(order_id,paypal_order_id) VALUES (?,?)", (self.id, 'TEST'))
        store.mark_paid(self.path, self.id, 'CAP', {})
        self.cfg = {'JSM_COMMERCE_DB_PATH':self.path,'COMMERCE_MAIL_FROM':'books@jsmcoop.com', 'COMMERCE_MAIL_REPLY_TO':'books@jsmcoop.com','COMMERCE_SANDBOX_INBOX':'owner@example.com','COMMERCE_SMTP_HOST':'smtp.example.com','COMMERCE_SMTP_PORT':587,'COMMERCE_SMTP_USERNAME':'user','COMMERCE_SMTP_PASSWORD':'secret'}
        email.migrate(self.path)

    def tearDown(self): self.temp.cleanup()

    def test_order_snapshot_and_sandbox_recipient(self):
        message = email.render(store.get_order(self.path, self.id), 'order_confirmation', self.cfg, 1)
        self.assertEqual(message['To'], 'owner@example.com')
        body = message.get_body(preferencelist=('plain',)).get_content()
        for expected in ('$32.99', '$7.95', '$2.87', '$43.81', 'January 19', 'Preorder', 'verified and captured'):
            self.assertIn(expected, body)
        self.assertNotIn('fake@buyer.test', str(message))

    def test_restart_does_not_resend_ambiguous_delivery(self):
        with sqlite3.connect(self.path) as db: db.execute("UPDATE notifications SET status='sending' WHERE kind='order_confirmation'")
        email.migrate(self.path)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT status FROM notifications WHERE kind='order_confirmation'").fetchone()[0], 'uncertain')
            self.assertEqual(db.execute("SELECT count(*) FROM notifications WHERE kind='admin_order_confirmation'").fetchone()[0], 1)

    def test_connection_failure_retries_without_losing_order(self):
        with patch('commerce_email.smtplib.SMTP', side_effect=OSError('connection failed')):
            self.assertTrue(email.process_one(self.cfg))
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT status,attempts,last_error FROM notifications WHERE kind='order_confirmation'").fetchone(), ('retry',1,'OSError'))
        self.assertEqual(store.get_order(self.path,self.id)['status'], 'paid')

    def test_failed_delivery_retries_without_changing_paid_order(self):
        with patch('commerce_email.smtplib.SMTP', side_effect=OSError('offline')):
            email.process_one(self.cfg)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE notifications SET next_attempt_at=NULL WHERE kind='order_confirmation'")
        with patch('commerce_email.smtplib.SMTP') as smtp:
            email.process_one(self.cfg)
            smtp.return_value.__enter__.return_value.send_message.assert_called_once()
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT status,attempts FROM notifications WHERE kind='order_confirmation'").fetchone(), ('sent',2))
        self.assertEqual(store.get_order(self.path, self.id)['status'], 'paid')

    def test_partial_refund_confirmation_uses_persisted_breakdown(self):
        adjustment,created=store.begin_partial_refund(self.path,self.id,'d'*32,1000,0,70)
        self.assertTrue(created)
        store.finish_partial_refund(self.path,adjustment['id'],'PARTIAL1')
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE notifications SET status='sent' WHERE kind IN ('order_confirmation','admin_order_confirmation')")
        with patch('commerce_email.smtplib.SMTP') as smtp:
            self.assertTrue(email.process_one(self.cfg))
            message=smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
        body=message.get_body(preferencelist=('plain',)).get_content()
        self.assertIn('Refund amount: $10.70',body)
        self.assertIn('merchandise $10.00; shipping $0.00; tax $0.70',body)
        self.assertEqual(message['To'],'owner@example.com')

    def test_refund_uses_complete_approved_address_and_rejects_missing_street(self):
        order = store.get_order(self.path, self.id)
        order['approved_shipping'] = {'address': {'address_line_1': '1 Test St', 'address_line_2': 'Unit 4', 'admin_area_2': 'Miami', 'admin_area_1': 'FL', 'postal_code': '33101', 'country_code': 'US'}}
        order['refund_adjustment'] = {'amount_cents': 107, 'merchandise_cents': 100, 'shipping_cents': 0, 'tax_cents': 7}
        body = email.render(order, 'partial_refund:1', self.cfg, 42).get_body(preferencelist=('plain',)).get_content()
        self.assertIn('Shipping address: 1 Test St, Unit 4, Miami, FL, 33101, US', body)
        order['approved_shipping']['address']['address_line_1'] = ''
        with self.assertRaisesRegex(ValueError, 'Shipping address is incomplete'):
            email.render(order, 'partial_refund:1', self.cfg, 42)

    def test_distinct_delay_notices_retain_content_and_use_owner_inbox(self):
        store.queue_shipping_delay(self.path, self.id, 'A printer delay.', '2027-02-20', '2027-02-01')
        store.queue_shipping_delay(self.path, self.id, 'A further delay.', '2027-03-20', '2027-03-01')
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE notifications SET status='sent' WHERE kind IN ('order_confirmation','admin_order_confirmation')")
        with patch('commerce_email.smtplib.SMTP') as smtp:
            self.assertTrue(email.process_one(self.cfg))
            self.assertTrue(email.process_one(self.cfg))
            sent = [c.args[0] for c in smtp.return_value.__enter__.return_value.send_message.call_args_list]
        self.assertEqual(len(sent), 2)
        self.assertEqual([str(m['To']) for m in sent], ['owner@example.com', 'owner@example.com'])
        self.assertIn('A printer delay.', sent[0].get_body(preferencelist=('plain',)).get_content())
        self.assertIn('A further delay.', sent[1].get_body(preferencelist=('plain',)).get_content())

    def test_production_routes_customer_and_admin_separately(self):
        order = store.get_order(self.path, self.id)
        cfg = {**self.cfg, 'MODE':'production', 'COMMERCE_ADMIN_INBOX':'admin@example.com'}
        customer = email.render(order, 'order_confirmation', cfg, 1)
        admin = email.render(order, 'admin_order_confirmation', cfg, 2)
        self.assertEqual(customer['To'], 'fake@buyer.test')
        self.assertEqual(admin['To'], 'admin@example.com')
        self.assertNotIn('SANDBOX', str(customer))
        self.assertNotIn('SANDBOX', str(admin))

    def test_production_worker_requires_explicit_delivery_gate(self):
        env = {**self.cfg, 'COMMERCE_SMTP_PORT':'587', 'COOKBOOK_PREORDER_MODE':'production', 'COMMERCE_ADMIN_INBOX':'admin@example.com'}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ValueError): email.config()
            with patch.dict(os.environ, {'COMMERCE_PRODUCTION_EMAIL_ENABLED':'1'}):
                self.assertEqual(email.config()['MODE'], 'production')

    def test_database_environment_must_match_worker(self):
        with self.assertRaises(ValueError): email.migrate(self.path, 'production')
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE deployment_identity (environment TEXT)')
            db.execute("INSERT INTO deployment_identity VALUES ('production')")
        with self.assertRaises(ValueError): email.migrate(self.path, 'sandbox')
        email.migrate(self.path, 'production')

    def test_incomplete_sandbox_config_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError): email.config()

if __name__ == '__main__': unittest.main()
