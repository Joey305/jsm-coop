import unittest
import sqlite3
import re
import preorder_store as store
import tempfile
from pathlib import Path
from deploy.randy_commerce.init_production_staging import initialize
from deploy.randy_jsmcoop import commerce_store
from unittest.mock import patch
import app as site
import cookbook_preorders as checkout


class ProductionPayPalSafetyTests(unittest.TestCase):
    def test_public_launch_allows_only_verified_miami_dade(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/'prod'; initialize(base); path=str(base/'data'/'commerce.sqlite3')
            store.record_jurisdiction_review(path,'FL','collect_florida','test review')
            cfg={'mode':'production','database':path,'controlled_test':False,'public_county':'Miami-Dade'}
            form={'country':'US','state':'FL','name':'Buyer','email':'buyer@example.test',
                  'line1':'1 Main St','city':'Miami','postal_code':'33101'}
            for county, expected in [('Broward, FL','cancelled'),('Miami-Dade, FL','pending')]:
                quote={'jurisdiction':county,'tax_cents':287,'source':'test','version':'2026'}
                with patch('production_tax.quote',return_value=quote), site.app.test_request_context('/books/diabetic-diets-2027/preorder/',method='POST',data=form):
                    result=checkout.submit_cart(cfg, {'paperback':2})
                    self.assertEqual(result.status_code,302 if expected=='cancelled' else 303)
                self.assertEqual(store.orders(path)[0]['status'],expected)
            with site.app.test_request_context('/books/diabetic-diets-2027/preorder/',method='POST',data={**form,'state':'CA'}):
                with self.assertRaisesRegex(ValueError,'not available'):
                    checkout.submit_cart(cfg, {'paperback':1})

    def test_public_checkout_fails_closed_without_county(self):
        cfg={'mode':'production','controlled_test':False,'window':'January','us_shipping':795,
             'release_qualified':True,'purchase_gate_file':'/tmp/unused','public_county':''}
        with patch.object(checkout,'provider_ready',return_value=True), patch.object(checkout,'production_purchase_gate',return_value=True):
            self.assertFalse(checkout.ready(cfg))
            self.assertFalse(checkout.ready({**cfg,'public_county':'Broward'}))
            self.assertTrue(checkout.ready({**cfg,'public_county':'Miami-Dade'}))
            self.assertTrue(checkout.ready({**cfg,'public_county':'ALL'}))

    def test_all_florida_counties_use_verified_quote(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/'prod'; initialize(base); path=str(base/'data'/'commerce.sqlite3')
            store.record_jurisdiction_review(path,'FL','collect_florida','Owner confirmed delivery-year rate')
            cfg={'mode':'production','database':path,'controlled_test':False,'public_county':'ALL'}
            form={'country':'US','state':'FL','name':'Buyer','email':'buyer@example.test',
                  'line1':'1 Main St','city':'Test','postal_code':'33001'}
            quote={'jurisdiction':'Broward, FL','tax_cents':297,'source':'test','version':'2026'}
            with patch('production_tax.quote',return_value=quote), site.app.test_request_context('/books/diabetic-diets-2027/preorder/',method='POST',data=form):
                self.assertEqual(checkout.submit_cart(cfg,{'paperback':1}).status_code,303)
            self.assertEqual(store.orders(path)[0]['tax_cents'],297)

    def test_no_general_sales_tax_states_require_recorded_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/'prod'; initialize(base); path=str(base/'data'/'commerce.sqlite3')
            cfg={'mode':'production','database':path,'controlled_test':False,'public_county':'Miami-Dade'}
            for state in ('NH','OR','CA'):
                store.record_jurisdiction_review(path,state,'no_collection','Official state revenue guidance: no general sales tax on goods')
                form={'country':'US','state':state,'name':'Buyer','email':'buyer@example.test',
                      'line1':'1 Main St','city':'Test','postal_code':'03031'}
                with site.app.test_request_context('/books/diabetic-diets-2027/preorder/',method='POST',data=form):
                    self.assertEqual(checkout.submit_cart(cfg, {'paperback':1}).status_code,303)
                order=store.orders(path)[0]
                self.assertEqual((order['tax_cents'],order['tax_quote']['jurisdiction']),(0,state))

    def test_out_of_state_checkout_only_pauses_when_explicitly_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/'prod'; initialize(base); path=str(base/'data'/'commerce.sqlite3')
            store.record_jurisdiction_review(path,'CA','no_collection','Owner confirmed no out-of-state obligation')
            with sqlite3.connect(path) as db:
                db.execute("INSERT INTO external_sales(source,external_ref,state,merchandise_cents,transaction_count,cookbook_campaign,paperback_units,hardcover_units,sale_date,created_at) VALUES ('test','test-90','CA',0,90,0,0,0,'2026-01-01','2026-01-01')")
            form={'country':'US','state':'CA','name':'Buyer','email':'buyer@example.test',
                  'line1':'1 Main St','city':'Test','postal_code':'90001'}
            cfg={'mode':'production','database':path,'controlled_test':False,'public_county':'Miami-Dade'}
            with site.app.test_request_context('/books/diabetic-diets-2027/preorder/',method='POST',data=form):
                self.assertEqual(checkout.submit_cart(cfg,{'paperback':1}).status_code,303)
            with sqlite3.connect(path) as db:
                db.execute("INSERT INTO commerce_settings(key,value) VALUES ('nexus_pause:CA',1)")
            with site.app.test_request_context('/books/diabetic-diets-2027/preorder/',method='POST',data=form):
                with self.assertRaisesRegex(ValueError,'temporarily paused'):
                    checkout.submit_cart(cfg,{'paperback':1})

    def test_controlled_checkout_rejects_another_county(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/'prod'; initialize(base); path=str(base/'data'/'commerce.sqlite3')
            store.record_jurisdiction_review(path,'FL','collect_florida','test review')
            cfg={'mode':'production','database':path,'controlled_test':True}
            form={'country':'US','state':'FL','name':'Buyer','email':'buyer@example.test',
                  'line1':'1 Main St','city':'Miami','postal_code':'33101'}
            with patch.dict(site.app.config, {'COOKBOOK_CONTROLLED_FL_COUNTY':'Miami-Dade'}), \
                 patch('production_tax.quote',return_value={'jurisdiction':'Broward, FL'}), \
                 site.app.test_request_context('/books/diabetic-diets-2027/preorder/',method='POST',data=form):
                result=checkout.submit_cart(cfg, {'paperback':1})
                self.assertEqual(result.status_code,302)
            self.assertEqual(store.orders(path)[0]['status'],'cancelled')

    def test_production_admin_identifies_live_orders(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / 'prod'; initialize(base)
            cfg = {'COOKBOOK_PREORDER_MODE':'production', 'JSM_COMMERCE_DB_PATH':str(base/'data'/'commerce.sqlite3'),
                   'SECRET_KEY':'test-secret', 'TESTING':True}
            with patch.dict(site.app.config, cfg), patch.dict('os.environ', {'ADMIN_PASSWORD':'strong-test-password'}):
                client = site.app.test_client()
                with client.session_transaction() as session: session['admin_logged_in'] = True
                page = client.get('/admin/cookbook-preorders/')
                self.assertEqual(page.status_code, 200)
                self.assertIn(b'Production orders', page.data)
                self.assertNotIn(b'Sandbox orders', page.data)
                self.assertNotIn(b'Sandbox shop', page.data)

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

    def test_simulated_production_checkout_gates_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/'prod'; initialize(base); path=str(base/'data'/'commerce.sqlite3')
            store.record_jurisdiction_review(path,'FL','collect_florida','Qualified test review')
            config={'COOKBOOK_PREORDER_MODE':'production','JSM_COMMERCE_DB_PATH':path,
                'COOKBOOK_LIVE_PAYPAL_CLIENT_ID':'client','COOKBOOK_LIVE_PAYPAL_SECRET':'secret',
                'COOKBOOK_LIVE_PAYPAL_WEBHOOK_ID':'webhook','COOKBOOK_LIVE_MERCHANT_ID':'MERCHANT',
                'COOKBOOK_PRODUCTION_RELEASE_QUALIFIED':'1','COOKBOOK_PRODUCTION_GATE_FILE':str(base/'purchase.gate'),
                'COOKBOOK_CONTROLLED_TEST':'1','COOKBOOK_CONTROLLED_FL_COUNTY':'Miami-Dade',
                'COOKBOOK_US_SHIPPING_CENTS':'795','COOKBOOK_SHIPPING_WINDOW':'January',
                'FLORIDA_ADDRESS_REFERENCE_DB_PATH':'fixture','FLORIDA_ADDRESS_REFERENCE_2026_DB_PATH':'fixture',
                'SECRET_KEY':'test-secret','SITE_DOMAIN':'https://example.test','TESTING':True}
            gate=base/'purchase.gate'; gate.write_text('enabled\n'); gate.chmod(0o600)
            address={'address_line_1':'1 Test St','admin_area_2':'Miami','admin_area_1':'FL','postal_code':'33101','country_code':'US'}
            found={'county':'MIAMI-DADE','county_id':'086','source':'fixture','dataset_sha256':'fixture','dataset_effective':'fixture','dataset_authenticity':'fixture'}
            calls=[]
            def paypal(cfg,method,url,**kwargs):
                calls.append((method,url))
                if 'verify-webhook' in url: return {'verification_status':'SUCCESS'}
                if url=='/v2/checkout/orders':
                    self.assertEqual(kwargs['body']['purchase_units'][0]['payee']['merchant_id'],'MERCHANT')
                    return {'id':'ORDERLIVE','links':[{'rel':'approve','href':'https://www.paypal.com/checkoutnow?token=ORDERLIVE'}]}
                order=store.orders(path)[0]
                unit={'custom_id':order['id'],'payee':{'merchant_id':'MERCHANT'},'amount':{'currency_code':'USD','value':checkout.money(order['total_cents'])},'shipping':{'name':{'full_name':'Test Buyer'},'address':address}}
                if method=='GET':return {'id':'ORDERLIVE','status':'APPROVED','purchase_units':[unit]}
                unit['payments']={'captures':[{'id':'CAPTURELIVE','status':'COMPLETED','amount':{'currency_code':'USD','value':checkout.money(order['total_cents'])}}]}
                return {'id':'ORDERLIVE','status':'COMPLETED','purchase_units':[unit]}
            with patch.dict(site.app.config,config), patch.object(checkout,'paypal',side_effect=paypal), patch('production_tax.lookup',return_value=found):
                client=site.app.test_client();page=client.get('/books/diabetic-diets-2027/preorder/')
                self.assertEqual(page.status_code,200);self.assertNotIn(b'SANDBOX TEST',page.data)
                csrf=re.search(rb'name="csrf_token" value="([^"]+)',page.data).group(1).decode()
                form={'csrf_token':csrf,'paperback':'1','hardcover':'0','country':'US','name':'Test Buyer','email':'buyer@example.test','line1':'1 Test St','city':'Miami','state':'FL','postal_code':'33101'}
                quote=client.post('/books/diabetic-diets-2027/preorder/',data=form)
                self.assertEqual(quote.status_code,303)
                self.assertNotIn(b'SANDBOX TEST',client.get(quote.location).data)
                self.assertEqual(client.post(quote.location,data={'csrf_token':csrf}).status_code,303)
                self.assertEqual(client.get('/books/diabetic-diets-2027/preorder/approved/?token=ORDERLIVE').status_code,200)
                self.assertEqual(client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,302)
                order=store.orders(path)[0];self.assertEqual(order['status'],'paid');self.assertEqual(order['total_cents'],4381)
                gate.unlink()
                self.assertEqual(client.get('/books/diabetic-diets-2027/preorder/').status_code,503)
                self.assertEqual(client.get('/books/diabetic-diets-2027/preorder/complete/').status_code,200)
                event={'event_type':'PAYMENT.CAPTURE.COMPLETED','resource':{'id':'CAPTURELIVE','supplementary_data':{'related_ids':{'order_id':'ORDERLIVE'}}}}
                self.assertEqual(client.post('/paypal/cookbooks/webhook/',json=event).status_code,204)
                self.assertEqual(sum(url.endswith('/capture') for _,url in calls),1)

    def test_revoked_review_invalidates_an_existing_quote(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/'prod'; initialize(base); path=str(base/'data'/'commerce.sqlite3')
            store.record_jurisdiction_review(path,'FL','collect_florida','Qualified test review')
            with sqlite3.connect(path) as db:
                reviewed=db.execute("SELECT reviewed_at FROM jurisdiction_reviews WHERE state='FL'").fetchone()[0]
            order={'address':{'state':'FL'},'tax_quote':{'version':str(datetime.now(ZoneInfo('America/New_York')).year),'review_date':reviewed,'jurisdiction':'Miami-Dade, FL'}}
            with patch.dict(site.app.config,{'COOKBOOK_PREORDER_MODE':'production','JSM_COMMERCE_DB_PATH':path,'COOKBOOK_PUBLIC_FL_COUNTY':'Miami-Dade','COOKBOOK_CONTROLLED_TEST':''}), site.app.app_context():
                self.assertTrue(checkout.current_tax_quote(order))
                store.record_jurisdiction_review(path,'FL','hold','Review withdrawn')
                self.assertFalse(checkout.current_tax_quote(order))

    def test_completed_capture_requires_configured_merchant(self):
        order={'paypal_order_id':'ORDERLIVE','id':'order-id','country':'US','total_cents':4381,'approved_shipping':None}
        payload={'id':'ORDERLIVE','status':'COMPLETED','purchase_units':[{'custom_id':'order-id','payee':{'merchant_id':'OTHER'},'shipping':{'name':{'full_name':'Test'},'address':{'address_line_1':'1 Test St','admin_area_2':'Miami','postal_code':'33101','country_code':'US'}},'payments':{'captures':[{'id':'CAP','status':'COMPLETED','amount':{'currency_code':'USD','value':'43.81'}}]}}]}
        with self.assertRaises(ValueError): checkout.verified_capture(payload,order,{'mode':'production','merchant_id':'MERCHANT'})

    def test_purchase_gate_rejects_missing_unsafe_and_symlink_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'gate'
            self.assertFalse(checkout.production_purchase_gate(str(path)))
            path.write_text('enabled\n'); path.chmod(0o644)
            self.assertFalse(checkout.production_purchase_gate(str(path)))
            path.chmod(0o600)
            self.assertTrue(checkout.production_purchase_gate(str(path)))
            link=Path(tmp)/'link';link.symlink_to(path)
            self.assertFalse(checkout.production_purchase_gate(str(link)))
            path.write_text('enabled')
            self.assertFalse(checkout.production_purchase_gate(str(path)))

    def test_private_production_admin_login_has_csrf_and_throttle(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/'prod';initialize(base);path=str(base/'data'/'commerce.sqlite3')
            config={'COOKBOOK_PREORDER_MODE':'production','JSM_COMMERCE_DB_PATH':path,'SECRET_KEY':'production-test-secret','TESTING':True}
            with patch.dict(site.app.config,config), patch.dict('os.environ',{'ADMIN_USERNAME':'owner','ADMIN_PASSWORD':'long-test-password'}):
                client=site.app.test_client()
                self.assertEqual(client.post('/admin/login',data={'username':'owner','password':'long-test-password'}).status_code,400)
                page=client.get('/admin/login')
                csrf=re.search(rb'name="csrf_token" value="([^"]+)',page.data).group(1).decode()
                login=client.post('/admin/login',data={'username':'owner','password':'long-test-password','csrf_token':csrf})
                self.assertEqual(login.status_code,302)
                self.assertEqual(client.get('/admin/cookbook-preorders/').status_code,200)
                with sqlite3.connect(path) as db:db.execute('DELETE FROM admin_login_attempts')
                bad=site.app.test_client();page=bad.get('/admin/login')
                token=re.search(rb'name="csrf_token" value="([^"]+)',page.data).group(1).decode()
                for _ in range(10):self.assertEqual(bad.post('/admin/login',data={'username':'owner','password':'wrong','csrf_token':token}).status_code,200)
                self.assertEqual(bad.post('/admin/login',data={'username':'owner','password':'wrong','csrf_token':token}).status_code,429)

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
