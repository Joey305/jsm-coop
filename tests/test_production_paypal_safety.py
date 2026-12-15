import unittest
import sqlite3
import tempfile
from pathlib import Path
from deploy.randy_commerce.init_production_staging import initialize
from deploy.randy_jsmcoop import commerce_store
from unittest.mock import patch
import app as site
import cookbook_preorders as checkout


class ProductionPayPalSafetyTests(unittest.TestCase):
    def test_production_credentials_are_separate_and_checkout_stays_disabled(self):
        values = {'COOKBOOK_PREORDER_MODE':'production', 'JSM_COMMERCE_DB_PATH':'/tmp/nonexistent.sqlite3',
                  'COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID':'sandbox-client', 'COOKBOOK_SANDBOX_PAYPAL_SECRET':'sandbox-secret',
                  'COOKBOOK_LIVE_PAYPAL_CLIENT_ID':'live-client', 'COOKBOOK_LIVE_PAYPAL_SECRET':'live-secret',
                  'COOKBOOK_LIVE_PAYPAL_WEBHOOK_ID':'live-webhook', 'COOKBOOK_LIVE_MERCHANT_ID':'MERCHANT',
                  'COOKBOOK_US_SHIPPING_CENTS':'795', 'COOKBOOK_SHIPPING_WINDOW':'January', 'SECRET_KEY':'secret'}
        with patch.dict(site.app.config, values), site.app.app_context():
            cfg = checkout.settings()
            self.assertEqual((cfg['client'], cfg['secret'], cfg['webhook_id']), ('live-client','live-secret','live-webhook'))
            self.assertEqual(checkout.paypal_api_base(cfg), 'https://api-m.paypal.com')
            self.assertFalse(checkout.ready(cfg))
        with patch.dict(site.app.config, values):
            self.assertEqual(site.app.test_client().get('/books/diabetic-diets-2027/preorder/').status_code, 503)

    def test_production_webhook_stays_available_while_purchases_are_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)/'prod'; initialize(base); path = str(base/'data'/'commerce.sqlite3')
            with sqlite3.connect(path) as db:
                db.execute("INSERT INTO jurisdiction_reviews VALUES ('FL','collect_florida','test','2026-12-01')")
            customer={'name':'Test','email':'buyer@example.test','address':{'line1':'1 Test St','city':'Miami','state':'FL','postal_code':'33101','country':'US'}}
            order=commerce_store.reserve(path,{'paperback':1},customer)
            with sqlite3.connect(path) as db:
                db.execute("UPDATE orders SET status='paid' WHERE id=?",(order['id'],))
                db.execute("INSERT INTO payments(order_id,paypal_order_id,capture_id) VALUES (?,?,?)",(order['id'],'ORDERLIVE','CAPTURELIVE'))
            config={'COOKBOOK_PREORDER_MODE':'production','JSM_COMMERCE_DB_PATH':path,
                'COOKBOOK_LIVE_PAYPAL_CLIENT_ID':'client','COOKBOOK_LIVE_PAYPAL_SECRET':'secret',
                'COOKBOOK_LIVE_PAYPAL_WEBHOOK_ID':'webhook','COOKBOOK_LIVE_MERCHANT_ID':'MERCHANT',
                'COOKBOOK_US_SHIPPING_CENTS':'795','COOKBOOK_SHIPPING_WINDOW':'January','SECRET_KEY':'test-secret','TESTING':True}
            event={'event_type':'PAYMENT.CAPTURE.COMPLETED','resource':{'id':'CAPTURELIVE','supplementary_data':{'related_ids':{'order_id':'ORDERLIVE'}}}}
            with patch.dict(site.app.config,config), patch.object(checkout,'paypal',return_value={'verification_status':'SUCCESS'}):
                with site.app.app_context():
                    cfg=checkout.settings(); self.assertTrue(checkout.provider_ready(cfg)); self.assertFalse(checkout.ready(cfg))
                client=site.app.test_client()
                self.assertEqual(client.get('/books/diabetic-diets-2027/preorder/').status_code,503)
                self.assertEqual(client.post('/paypal/cookbooks/webhook/',json=event).status_code,204)
                self.assertEqual(client.post('/paypal/cookbooks/webhook/',json=event).status_code,204)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM notifications').fetchone()[0],0)

    def test_production_approval_host_and_merchant_fail_closed(self):
        cfg = {'mode':'production', 'merchant_id':'MERCHANT'}
        link = {'links':[{'rel':'approve','href':'https://www.paypal.com/checkoutnow?token=test'}]}
        self.assertIn('www.paypal.com', checkout.approval_link(link,cfg))
        with self.assertRaises(ValueError): checkout.approval_link(link, {'mode':'sandbox'})
        checkout.verify_payee({'payee':{'merchant_id':'MERCHANT'}}, cfg)
        for unit in ({}, {'payee':{'merchant_id':'OTHER'}}):
            with self.assertRaises(ValueError): checkout.verify_payee(unit, cfg)
        with self.assertRaises(ValueError): checkout.paypal_api_base({'mode':'disabled'})


if __name__ == '__main__': unittest.main()
