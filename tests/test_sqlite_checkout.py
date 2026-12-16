import re
import subprocess
import sys
import os
import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import requests
import app as site
import cookbook_preorders as checkout
import preorder_store as store

FORM = {'paperback':'1','hardcover':'1','country':'US','name':'Test Buyer','email':'buyer@example.test','line1':'1 Test St','line2':'','city':'Miami','state':'FL','postal_code':'33032'}
ADDRESS = {'country_code':'US','address_line_1':'1 Test St','admin_area_2':'Miami','admin_area_1':'FL','postal_code':'33032'}

class CheckoutTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=str(Path(self.temp.name)/'commerce.sqlite3')
        store.initialize(self.path)
        self.config=patch.dict(site.app.config, {'TESTING':True,'SECRET_KEY':'test-secret','SITE_DOMAIN':'https://example.test','COOKBOOK_PREORDER_MODE':'sandbox','JSM_COMMERCE_DB_PATH':self.path,'FLORIDA_ADDRESS_REFERENCE_DB_PATH':'fixture','COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID':'fake','COOKBOOK_SANDBOX_PAYPAL_SECRET':'fake','COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID':'fake','COOKBOOK_US_SHIPPING_CENTS':'795','COOKBOOK_SHIPPING_WINDOW':'January 19–31, 2027'})
        self.config.start()
        self.client=site.app.test_client()
        self.calls=[]
        self.simulate_timeout=False
        self.patcher=patch.object(checkout,'paypal',side_effect=self.paypal)
        self.patcher.start()
        self.geocoder=patch('sandbox_tax.lookup_reference', return_value={'county':'MIAMI-DADE','county_id':'086','source':'fixture','dataset_sha256':'fixture','dataset_effective':'2026-01-01','dataset_authenticity':'fixture'})
        self.geocoder.start()
    def tearDown(self):
        self.geocoder.stop(); self.patcher.stop(); self.config.stop(); self.temp.cleanup()
    def paypal(self,cfg,method,path,**kwargs):
        self.calls.append((method,path))
        if path=='/v2/checkout/orders':
            return {'id':'ORDER123','links':[{'rel':'approve','href':'https://www.sandbox.paypal.com/checkoutnow?token=ORDER123'}]}
        if path.endswith('/refund'):
            return {'id':'REF123','status':'COMPLETED','amount':{'currency_code':'USD','value':checkout.money(store.orders(self.path)[0]['total_cents'])}}
        order=store.orders(self.path)[0]
        unit={'custom_id':order['id'],'shipping':{'name':{'full_name':'Test Buyer'},'address':ADDRESS}}
        if method=='GET':
            unit['amount']={'currency_code':'USD','value':checkout.money(order['total_cents'])}
            return {'id':'ORDER123','status':'APPROVED','purchase_units':[unit]}
        if self.simulate_timeout: raise requests.Timeout()
        unit['payments']={'captures':[{'id':'CAP123','status':'COMPLETED','amount':{'currency_code':'USD','value':checkout.money(order['total_cents'])}}]}
        return {'id':'ORDER123','status':'COMPLETED','purchase_units':[unit]}
    def begin(self):
        response=self.client.get('/books/diabetic-diets-2027/preorder/')
        self.assertEqual(response.status_code,200)
        csrf=re.search(rb'name="csrf_token" value="([^"]+)',response.data).group(1).decode()
        response=self.client.post('/books/diabetic-diets-2027/preorder/',data={**FORM,'csrf_token':csrf})
        self.assertEqual(response.status_code,303)
        self.assertEqual(store.orders(self.path)[0]['status'],'pending')
        quote=self.client.get(response.location)
        self.assertEqual(quote.status_code,200)
        self.assertIn(b'91.95', quote.data)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.client.post(response.location,data={'csrf_token':csrf}).status_code,303)
        self.assertEqual(self.client.get('/books/diabetic-diets-2027/preorder/approved/?token=ORDER123').status_code,200)
        return csrf
    def test_state_selection_is_standard_and_invalid_value_cannot_reserve(self):
        page=self.client.get('/books/diabetic-diets-2027/preorder/')
        self.assertIn(b'<option value="FL">Florida</option>',page.data)
        self.assertIn(b'<option value="CA">California</option>',page.data)
        self.assertIn(b'$80.00',page.data)
        csrf=re.search(rb'name="csrf_token" value="([^"]+)',page.data).group(1).decode()
        result=self.client.post('/books/diabetic-diets-2027/preorder/',data={**FORM,'state':'Florida','csrf_token':csrf},follow_redirects=True)
        self.assertIn(b'Choose a valid U.S. state',result.data)
        self.assertEqual(store.orders(self.path),[])

    def test_expired_cancellation_returns_to_checkout_without_warning(self):
        import sqlite3
        self.begin()
        order=store.orders(self.path)[0]
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE orders SET expires_at='2000-01-01T00:00:00+00:00' WHERE id=?",(order['id'],))
        response=self.client.get('/books/diabetic-diets-2027/preorder/cancelled/',follow_redirects=True)
        self.assertEqual(response.status_code,200)
        self.assertIn(b'already expired or been cancelled',response.data)
        self.assertEqual(store.get_order(self.path,order['id'])['status'],'cancelled')

    def test_review_contact_links_to_public_website(self):
        self.begin()
        self.simulate_timeout=True
        with self.client.session_transaction() as session:
            csrf=session['cookbook_csrf']
        response=self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf})
        self.assertEqual(response.status_code,409)
        self.assertIn(b'href="https://jsmcoop.com/contact"',response.data)

    def test_paypal_checkout_uses_the_taxed_shipping_address(self):
        self.begin()
        order = store.orders(self.path)[0]
        with site.app.test_request_context('/'):
            body = checkout.paypal_body(order)
        self.assertEqual(body['payment_source']['paypal']['experience_context']['shipping_preference'], 'SET_PROVIDED_ADDRESS')
        self.assertEqual(body['purchase_units'][0]['shipping']['address'], {
            'address_line_1': '1 Test St', 'admin_area_2': 'Miami',
            'admin_area_1': 'FL', 'postal_code': '33032', 'country_code': 'US'})
        self.assertEqual(body['purchase_units'][0]['shipping']['name']['full_name'], 'Test Buyer')

    def test_checkout_capture_and_restart(self):
        csrf=self.begin()
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,302)
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,302)
        self.assertEqual(sum(path.endswith('/capture') for _,path in self.calls),1)
        store.initialize(self.path)
        order=store.orders(self.path)[0]
        self.assertEqual((order['status'],order['total_cents'],order['buyer']['address']['postal_code']),('paid',9195,'33032'))
        self.assertEqual(store.inventory(self.path)['hardcover']['remaining'],24)
        result=subprocess.run([sys.executable, '-c', 'import preorder_store,sys; print(preorder_store.get_order(sys.argv[1],sys.argv[2])["status"])', self.path, order['id']], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), 'paid')
        with patch.dict(os.environ, {'ADMIN_PASSWORD':'sandbox-password'}):
            with self.client.session_transaction() as session:
                session['admin_logged_in']=True
            admin=self.client.get('/admin/cookbook-preorders/')
            self.assertEqual(admin.status_code,200)
            self.assertIn(order['id'].encode(),admin.data)
    def test_confirmation_outbox_survives_restart_and_simulated_delivery(self):
        import sqlite3
        csrf=self.begin()
        self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf})
        store.initialize(self.path)
        with sqlite3.connect(self.path) as db:
            notification_id,kind,status=db.execute('SELECT id,kind,status FROM notifications').fetchone()
        self.assertEqual((kind,status),('order_confirmation','pending'))
        sent=[]
        store.deliver_notification(self.path,notification_id,lambda **message:sent.append(message))
        self.assertEqual(sent[0]['order']['status'],'paid')
        with self.assertRaises(ValueError): store.deliver_notification(self.path,notification_id,lambda **message:sent.append(message))
        self.assertEqual(len(sent),1)

    def test_duplicate_capture_webhook_acknowledges_without_duplicate_notifications(self):
        import sqlite3
        csrf = self.begin()
        self.client.post('/books/diabetic-diets-2027/preorder/capture/', data={'csrf_token': csrf})
        order = store.orders(self.path)[0]
        event = {'event_type': 'PAYMENT.CAPTURE.COMPLETED', 'resource': {
            'id': 'CAP123', 'supplementary_data': {'related_ids': {'order_id': 'ORDER123'}}}}
        with patch.object(checkout, 'paypal', return_value={'verification_status': 'SUCCESS'}):
            for _ in range(2):
                self.assertEqual(self.client.post('/paypal/cookbooks/webhook/', json=event).status_code, 204)
            event['resource']['id'] = 'CONFLICT'
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/', json=event).status_code, 409)
        with sqlite3.connect(self.path) as db:
            rows = db.execute('SELECT kind, count(*) FROM notifications WHERE order_id=? GROUP BY kind ORDER BY kind', (order['id'],)).fetchall()
        self.assertEqual(rows, [('admin_order_confirmation', 1), ('order_confirmation', 1)])
        self.assertEqual(store.get_order(self.path, order['id'])['status'], 'paid')

    def test_partial_refund_idempotency_balance_and_reconciliation(self):
        import sqlite3
        csrf=self.begin()
        self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf})
        order=store.orders(self.path)[0]
        unit={'custom_id':order['id'],'shipping':{'name':{'full_name':'Test Buyer'},'address':ADDRESS},'payments':{'captures':[{'id':'CAP123','status':'COMPLETED','amount':{'currency_code':'USD','value':checkout.money(order['total_cents'])}}]}}
        complete={'id':'ORDER123','status':'COMPLETED','purchase_units':[unit]}
        calls=[]
        def provider(cfg,method,path,**kwargs):
            calls.append((method,path))
            if path.endswith('/refund'):
                return {'id':'REFPART1','status':'COMPLETED','custom_id':kwargs['body']['custom_id'],'amount':kwargs['body']['amount']}
            return complete
        key='a'*32
        with site.app.app_context(),patch.object(checkout,'paypal',side_effect=provider):
            cfg=checkout.settings()
            first=checkout.issue_partial_refund(cfg,order['id'],key,1000,0,70)
            again=checkout.issue_partial_refund(cfg,order['id'],key,1000,0,70)
            self.assertEqual((first['status'],again['status']),('completed','completed'))
            self.assertEqual(sum(path.endswith('/refund') for _,path in calls),1)
            with self.assertRaises(ValueError): checkout.issue_partial_refund(cfg,order['id'],key,1001,0,70)
            with self.assertRaises(ValueError): checkout.issue_partial_refund(cfg,order['id'],'b'*32,order['subtotal_cents'],0,0)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT status,amount_cents FROM refund_adjustments").fetchone(),('completed',1070))
            self.assertEqual(db.execute("SELECT count(*) FROM notifications WHERE kind LIKE 'partial_refund:%'").fetchone()[0],1)
        self.assertEqual(store.get_order(self.path,order['id'])['status'],'paid')
        self.assertTrue(store.known_partial_refund(self.path,'CAP123','REFPART1',1070))
        event={'event_type':'PAYMENT.CAPTURE.REFUNDED','resource':{'id':'REFPART1','status':'COMPLETED','amount':{'currency_code':'USD','value':'10.70'},'links':[{'rel':'up','href':'https://api-m.sandbox.paypal.com/v2/payments/captures/CAP123'}]}}
        with patch.object(checkout,'paypal',return_value={'verification_status':'SUCCESS'}):
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/',json=event).status_code,204)
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/',json=event).status_code,204)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM notifications WHERE kind LIKE 'partial_refund:%'").fetchone()[0],1)
        with self.assertRaises(ValueError): store.begin_refund(self.path,order['id'])

    def test_uncertain_partial_refund_is_not_repeated_and_can_be_verified(self):
        import requests
        csrf=self.begin();self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf})
        order=store.orders(self.path)[0]
        unit={'custom_id':order['id'],'shipping':{'name':{'full_name':'Test Buyer'},'address':ADDRESS},'payments':{'captures':[{'id':'CAP123','status':'COMPLETED','amount':{'currency_code':'USD','value':checkout.money(order['total_cents'])}}]}}
        complete={'id':'ORDER123','status':'COMPLETED','purchase_units':[unit]};calls=[]
        def provider(cfg,method,path,**kwargs):
            calls.append((method,path))
            if path.endswith('/refund'): raise requests.Timeout()
            if '/refunds/' in path:return {'id':'REFPART2','status':'COMPLETED','custom_id':pending['id'],'amount':{'currency_code':'USD','value':'1.00'},'links':[{'rel':'up','href':'https://api-m.sandbox.paypal.com/v2/payments/captures/CAP123'}]}
            return complete
        with site.app.app_context(),patch.object(checkout,'paypal',side_effect=provider):
            cfg=checkout.settings();key='c'*32
            with self.assertRaises(ValueError):checkout.issue_partial_refund(cfg,order['id'],key,100,0,0)
            pending=checkout.issue_partial_refund(cfg,order['id'],key,100,0,0)
            self.assertEqual(pending['status'],'uncertain')
            self.assertEqual(sum(path.endswith('/refund') for _,path in calls),1)
            checkout.reconcile_partial_refund(cfg,pending['id'],'REFPART2')
            self.assertEqual(store.partial_refund(self.path,pending['id'])['status'],'completed')

    def test_verified_full_refund_webhook_is_idempotent_and_partial_is_blocked(self):
        csrf = self.begin()
        self.client.post('/books/diabetic-diets-2027/preorder/capture/', data={'csrf_token': csrf})
        order = store.orders(self.path)[0]
        event = {'event_type': 'PAYMENT.CAPTURE.REFUNDED', 'resource': {
            'id': 'REF123', 'status': 'COMPLETED',
            'amount': {'currency_code': 'USD', 'value': checkout.money(order['total_cents'])},
            'links': [{'rel': 'up', 'href': 'https://api-m.sandbox.paypal.com/v2/payments/captures/CAP123'}]}}
        with patch.object(checkout, 'paypal', return_value={'verification_status': 'FAILURE'}):
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/', json=event).status_code, 400)
        with patch.object(checkout, 'paypal', return_value={'verification_status': 'SUCCESS'}):
            event['resource']['amount']['value'] = '1.00'
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/', json=event).status_code, 503)
            self.assertEqual(store.get_order(self.path, order['id'])['status'], 'paid')
            event['resource']['amount']['value'] = checkout.money(order['total_cents'])
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/', json=event).status_code, 204)
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/', json=event).status_code, 204)
            self.assertEqual(store.get_order(self.path, order['id'])['status'], 'refunded')
            store.finish_refund(self.path, order['id'], 'REF123')
            self.assertEqual(store.inventory(self.path)['hardcover']['remaining'], 24)

    def test_pending_refund_is_not_repeated_and_completes_after_paypal_verification(self):
        import sqlite3
        csrf = self.begin()
        self.client.post('/books/diabetic-diets-2027/preorder/capture/', data={'csrf_token':csrf})
        order = store.orders(self.path)[0]
        result = {'id':'REFPENDING','status':'PENDING','amount':{'currency_code':'USD','value':checkout.money(order['total_cents'])}}
        with patch.object(checkout,'paypal',return_value=result), patch.dict(os.environ,{'ADMIN_PASSWORD':'sandbox-password'}):
            with self.client.session_transaction() as session:
                session['admin_logged_in']=True; session['admin_csrf_token']='admin-token'
            data={'action':'refund','order_id':order['id'],'csrf_token':'admin-token'}
            self.client.post('/admin/cookbook-preorders/',data=data)
            self.client.post('/admin/cookbook-preorders/',data=data)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT status,provider_refund_id FROM refunds').fetchone(),('pending','REFPENDING'))
            self.assertEqual(db.execute("SELECT count(*) FROM notifications WHERE kind='refund_confirmation'").fetchone()[0],0)
        with self.assertRaises(ValueError): store.mark_shipped(self.path,order['id'],'TEST','TEST')
        result.update(status='COMPLETED',links=[{'rel':'up','href':'https://api.sandbox.paypal.com/v2/payments/captures/CAP123'}])
        with site.app.app_context(), patch.object(checkout,'paypal',return_value=result):
            self.assertEqual(checkout.reconcile_full_refund(checkout.settings(),order['id']),'completed')
        self.assertEqual(store.get_order(self.path,order['id'])['status'],'refunded')
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT status FROM refunds').fetchone()[0],'completed')
            self.assertEqual(db.execute("SELECT count(*) FROM notifications WHERE kind='refund_confirmation'").fetchone()[0],1)

    def test_pending_refund_completes_from_verified_webhook(self):
        csrf = self.begin()
        self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf})
        order = store.orders(self.path)[0]
        store.begin_refund(self.path,order['id'])
        store.pending_refund(self.path,order['id'],'REFPENDING')
        event={'event_type':'PAYMENT.CAPTURE.REFUNDED','resource':{'id':'REFPENDING','status':'COMPLETED',
            'amount':{'currency_code':'USD','value':checkout.money(order['total_cents'])},
            'links':[{'rel':'up','href':'https://api.sandbox.paypal.com/v2/payments/captures/CAP123'}]}}
        with patch.object(checkout,'paypal',return_value={'verification_status':'SUCCESS'}):
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/',json=event).status_code,204)
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/',json=event).status_code,204)
        self.assertEqual(store.get_order(self.path,order['id'])['status'],'refunded')

    def test_admin_refund_is_durable_and_does_not_restock(self):
        import sqlite3
        csrf=self.begin()
        self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf})
        order=store.orders(self.path)[0]
        with patch.dict(os.environ, {'ADMIN_PASSWORD':'sandbox-password'}):
            with self.client.session_transaction() as session:
                session['admin_logged_in']=True
                session['admin_csrf_token']='admin-token'
            response=self.client.post('/admin/cookbook-preorders/', data={'action':'refund','order_id':order['id'],'csrf_token':'admin-token'})
            self.assertEqual(response.status_code,302)
            self.client.post('/admin/cookbook-preorders/', data={'action':'refund','order_id':order['id'],'csrf_token':'admin-token'})
        self.assertEqual(sum(path.endswith('/refund') for _,path in self.calls),1)
        self.assertEqual(store.get_order(self.path,order['id'])['status'],'refunded')
        self.assertEqual(store.inventory(self.path)['hardcover']['remaining'],24)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT status,provider_refund_id FROM refunds').fetchone(),('completed','REF123'))

    def test_unresolved_florida_never_creates_paypal_order(self):
        from florida_address_reference import AddressError
        self.geocoder.stop()
        with patch('sandbox_tax.lookup_reference', side_effect=AddressError()):
            html=self.client.get('/books/diabetic-diets-2027/preorder/').data
            csrf=re.search(rb'name="csrf_token" value="([^"]+)',html).group(1).decode()
            response=self.client.post('/books/diabetic-diets-2027/preorder/',data={**FORM,'csrf_token':csrf})
            self.assertEqual(response.status_code,302)
            self.assertTrue(response.location.endswith('/books/diabetic-diets-2027/preorder/'))
            self.assertIn(b'could not calculate a reliable sandbox tax quote', self.client.get(response.location).data)
            self.assertEqual(self.calls,[])
            self.assertEqual(store.orders(self.path)[0]['status'],'cancelled')
        self.geocoder.start()

    def test_second_florida_county_purchase(self):
        original=ADDRESS.copy()
        ADDRESS.update({'admin_area_2':'Tampa','postal_code':'33602'})
        try:
            with patch('sandbox_tax.lookup_reference',return_value={'county':'HILLSBOROUGH','county_id':'057','source':'fixture','dataset_sha256':'fixture','dataset_effective':'2026-01-01','dataset_authenticity':'fixture'}):
                html=self.client.get('/books/diabetic-diets-2027/preorder/').data
                csrf=re.search(rb'name="csrf_token" value="([^"]+)',html).group(1).decode()
                result=self.client.post('/books/diabetic-diets-2027/preorder/',data={**FORM,'city':'Tampa','postal_code':'33602','csrf_token':csrf})
                self.assertIn(b'92.37',self.client.get(result.location).data)
                self.client.post(result.location,data={'csrf_token':csrf})
                self.assertEqual(self.client.get('/books/diabetic-diets-2027/preorder/approved/?token=ORDER123').status_code,200)
                self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,302)
                self.assertEqual(store.orders(self.path)[0]['tax_cents'],644)
        finally:
            ADDRESS.clear(); ADDRESS.update(original)

    def test_out_of_state_sandbox_purchase(self):
        original=ADDRESS.copy()
        ADDRESS.update({'admin_area_1':'GA','admin_area_2':'Atlanta','postal_code':'30303'})
        try:
            html=self.client.get('/books/diabetic-diets-2027/preorder/').data
            csrf=re.search(rb'name="csrf_token" value="([^"]+)',html).group(1).decode()
            form={**FORM,'state':'GA','city':'Atlanta','postal_code':'30303','csrf_token':csrf}
            result=self.client.post('/books/diabetic-diets-2027/preorder/',data=form)
            quote=self.client.get(result.location)
            self.assertIn(b'85.93',quote.data)
            self.client.post(result.location,data={'csrf_token':csrf})
            self.assertEqual(self.client.get('/books/diabetic-diets-2027/preorder/approved/?token=ORDER123').status_code,200)
            self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,302)
            self.assertEqual(store.orders(self.path)[0]['tax_cents'],0)
        finally:
            ADDRESS.clear(); ADDRESS.update(original)

    def test_timeout_retains_allocation(self):
        csrf=self.begin(); self.simulate_timeout=True
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,409)
        self.assertEqual(store.orders(self.path)[0]['status'],'payment_uncertain')
        self.assertEqual(store.inventory(self.path)['hardcover']['remaining'],24)
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/cancelled/',data={'csrf_token':csrf}).status_code,409)
    def test_lost_capture_is_reconciled_without_another_capture(self):
        csrf=self.begin(); self.simulate_timeout=True
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,409)
        order=store.orders(self.path)[0]
        completed={'id':'ORDER123','status':'COMPLETED','purchase_units':[{'custom_id':order['id'],'shipping':{'name':{'full_name':'Test Buyer'},'address':ADDRESS},'payments':{'captures':[{'id':'CAP123','status':'COMPLETED','amount':{'currency_code':'USD','value':'91.95'}}]}}]}
        with site.app.app_context(), patch.object(checkout,'paypal',return_value=completed) as provider:
            checkout.reconcile_paid_order(checkout.settings(),order['id'])
        self.assertEqual(provider.call_args.args[1],'GET')
        self.assertEqual(store.get_order(self.path,order['id'])['status'],'paid')
        self.assertEqual(store.inventory(self.path)['hardcover']['remaining'],24)

    def test_concurrent_reservation(self):
        customer={'name':'Buyer','email':'x@example.test','address':{'line1':'1 Main','city':'Tampa','state':'FL','postal_code':'33602','country':'US'}}
        def buy(_):
            try: store.create_reservation(self.path,0,1,customer); return 1
            except store.InventoryError: return 0
        with ThreadPoolExecutor(max_workers=26) as pool:
            self.assertEqual(sum(pool.map(buy,range(26))),25)
    def test_expired_pending_releases_but_in_progress_never_expires(self):
        import sqlite3
        customer={'name':'Buyer','email':'x@example.test','address':{'line1':'1 Main','city':'Tampa','state':'FL','postal_code':'33602','country':'US'}}
        first=store.create_reservation(self.path,0,1,customer)
        second=store.create_reservation(self.path,0,1,customer)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE orders SET expires_at='2000-01-01T00:00:00+00:00' WHERE id IN (?,?)",(first['id'],second['id']))
            db.execute("UPDATE orders SET status='capture_in_progress' WHERE id=?",(second['id'],))
        self.assertEqual(store.inventory(self.path)['hardcover']['remaining'],24)
        self.assertEqual(store.get_order(self.path,first['id'])['status'],'cancelled')
        self.assertEqual(store.get_order(self.path,second['id'])['status'],'capture_in_progress')

    def test_changed_shipping_address_cannot_capture(self):
        csrf=self.begin()
        ADDRESS['address_line_1']='2 Different St'
        try:
            self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,409)
            self.assertFalse(any(path.endswith('/capture') for _,path in self.calls))
        finally:
            ADDRESS['address_line_1']='1 Test St'

    def test_admin_creates_retail_product_and_storefront_sells_it(self):
        with patch.dict(os.environ, {'ADMIN_PASSWORD':'sandbox-password'}):
            with self.client.session_transaction() as session:
                session['admin_logged_in']=True; session['admin_csrf_token']='admin-token'
            product={'csrf_token':'admin-token','product_id':'journal','product_name':'Wellness Journal','sku':'journal-a','variant_name':'Standard','price_cents':'1999','capacity':'5','purchase_type':'retail','commitment':'Ships in two business days','on_hand':'5','description':'A paper journal','isbn':'12345','active':'1'}
            response=self.client.post('/admin/commerce/products/',data=product)
            self.assertEqual(response.status_code,302)
            self.assertIn(b'Wellness Journal',self.client.get('/admin/commerce/products/').data)
            self.assertEqual(self.client.post('/admin/commerce/products/',data={**product,'csrf_token':'wrong'}).status_code,400)
        html=self.client.get('/shop/').data
        self.assertIn(b'Wellness Journal',html)
        self.assertRegex(html,rb'name="qty_journal-a"[^>]*max="5"')
        csrf=re.search(rb'name="csrf_token" value="([^"]+)',html).group(1).decode()
        response=self.client.post('/shop/',data={**FORM,'qty_journal-a':'1','csrf_token':csrf})
        self.assertEqual(response.status_code,303)
        self.assertIn(b'29.90',self.client.get(response.location).data)
        self.assertEqual(self.client.post(response.location,data={'csrf_token':csrf}).status_code,303)
        self.assertEqual(self.client.get('/books/diabetic-diets-2027/preorder/approved/?token=ORDER123').status_code,200)
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,302)
        order=store.orders(self.path)[0]
        self.assertEqual((order['status'],order['items'][0]['sku'],order['items'][0]['unit_cents'],order['items'][0]['purchase_type']),('paid','journal-a',1999,'retail'))
        self.assertEqual(order['items'][0]['fulfillment_commitment'],'Ships in two business days')
        self.assertIn(b'Wellness Journal',self.client.get('/books/diabetic-diets-2027/preorder/complete/').data)
        store.mark_shipped(self.path,order['id'],'TRACK123')
        self.assertEqual(next(p for p in store.product_catalog(self.path) if p['sku']=='journal-a')['on_hand'],4)
        with patch.dict(os.environ, {'ADMIN_PASSWORD':'sandbox-password'}):
            report=self.client.get('/admin/commerce/orders.csv')
            self.assertEqual(report.status_code,200)
            self.assertIn(order['id'].encode(),report.data)
            self.assertIn(b'merchandise_cents,shipping_cents,tax_cents',report.data)

    def test_concurrent_retail_cannot_exceed_physical_stock(self):
        customer={'name':'Buyer','email':'x@example.test','address':{'line1':'1 Main','city':'Tampa','state':'FL','postal_code':'33602','country':'US'}}
        store.save_product(self.path,product_id='stock',product_name='Stock',sku='stock-a',variant_name='Standard',price_cents=1500,capacity=5,purchase_type='retail',commitment='Ships soon',on_hand=5)
        def buy(_):
            try: store.create_cart_reservation(self.path,{'stock-a':1},customer); return 1
            except store.InventoryError: return 0
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(buy,range(6))),5)

    def test_preorder_to_retail_keeps_commitments_and_snapshots(self):
        customer={'name':'Buyer','email':'x@example.test','address':{'line1':'1 Main','city':'Tampa','state':'FL','postal_code':'33602','country':'US'}}
        details=dict(product_id='new',product_name='New Product',sku='new-a',variant_name='Standard',price_cents=1000,capacity=5,purchase_type='preorder',commitment='Ships in January',on_hand=0)
        store.save_product(self.path,**details)
        order=store.create_cart_reservation(self.path,{'new-a':2},customer)
        store.save_product(self.path,**{**details,'purchase_type':'retail','price_cents':1500,'capacity':2,'on_hand':0,'commitment':'Ships promptly'})
        self.assertEqual(store.get_order(self.path,order['id'])['items'][0]['purchase_type'],'preorder')
        self.assertEqual(store.get_order(self.path,order['id'])['items'][0]['unit_cents'],1000)
        with self.assertRaises(store.InventoryError): store.create_cart_reservation(self.path,{'new-a':1},customer)
        with self.assertRaises(store.InventoryError): store.save_product(self.path,**{**details,'purchase_type':'retail','capacity':3,'on_hand':0})

    def test_shipping_configuration_only_affects_future_orders(self):
        customer={'name':'Buyer','email':'x@example.test','address':{'line1':'1 Main','city':'Tampa','state':'FL','postal_code':'33602','country':'US'}}
        old=store.create_cart_reservation(self.path,{'paperback':1},customer)
        with patch.dict(os.environ, {'ADMIN_PASSWORD':'sandbox-password'}):
            with self.client.session_transaction() as session:
                session['admin_logged_in']=True; session['admin_csrf_token']='admin-token'
            self.assertEqual(self.client.post('/admin/commerce/shipping/',data={'csrf_token':'invalid','shipping_cents':'999','threshold_cents':'10000'}).status_code,400)
            self.assertEqual(self.client.post('/admin/commerce/shipping/',data={'csrf_token':'admin-token','shipping_cents':'999','threshold_cents':'10000'}).status_code,302)
        new=store.create_cart_reservation(self.path,{'paperback':1},customer)
        self.assertEqual(store.get_order(self.path,old['id'])['shipping_cents'],795)
        self.assertEqual(new['shipping_cents'],999)
        self.assertIn(b'100.00',self.client.get('/shop/').data)

    def test_repeat_delays_retain_responses_and_hold_shipment(self):
        import sqlite3
        csrf = self.begin()
        self.client.post('/books/diabetic-diets-2027/preorder/capture/', data={'csrf_token':csrf})
        order = store.orders(self.path)[0]
        store.set_limits(self.path, 100, 25, 100, 25)
        first = store.queue_shipping_delay(self.path, order['id'], 'The printer is delayed.', '2027-02-20', '2027-02-01')
        with self.assertRaises(ValueError): store.mark_shipped(self.path, order['id'], 'TRACK')
        store.record_delay_response(self.path, first, 'consented', 'Customer email dated January 20')
        second = store.queue_shipping_delay(self.path, order['id'], 'A further delay occurred.', '2027-03-20', '2027-03-01')
        with self.assertRaises(ValueError): store.mark_shipped(self.path, order['id'], 'TRACK')
        store.record_delay_response(self.path, second, 'cancel_requested', 'Customer requested cancellation')
        with self.assertRaises(ValueError): store.mark_shipped(self.path, order['id'], 'TRACK')
        history = store.shipping_delay_history(self.path)
        self.assertEqual([r['status'] for r in history], ['cancel_requested', 'consented'])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM notifications WHERE order_id=? AND kind LIKE 'shipping_delay:%'", (order['id'],)).fetchone()[0], 2)

    def test_fulfillment_export_and_tracking_keep_snapshot(self):
        import csv, io
        self.assertEqual(self.client.get('/admin/commerce/fulfillment.csv').status_code, 302)
        csrf = self.begin()
        self.client.post('/books/diabetic-diets-2027/preorder/capture/', data={'csrf_token':csrf})
        order = store.orders(self.path)[0]
        store.set_limits(self.path, 100, 25, 100, 25)
        store.mark_shipped(self.path, order['id'], 'TRACK123', 'Test carrier')
        with patch.dict(os.environ, {'ADMIN_PASSWORD':'sandbox-password'}):
            with self.client.session_transaction() as session: session['admin_logged_in']=True
            response = self.client.get('/admin/commerce/fulfillment.csv')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        rows = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['address_line_1'], '1 Test St')
        self.assertEqual(rows[0]['city'], 'Miami')
        self.assertEqual(rows[0]['postal_code'], '33032')
        self.assertEqual(rows[0]['carrier'], 'Test carrier')
        self.assertEqual(rows[0]['tracking_number'], 'TRACK123')
        self.assertEqual(store.get_order(self.path, order['id'])['status'], 'shipped')

    def test_state_sales_admin_requires_auth_and_csrf(self):
        self.assertEqual(self.client.get('/admin/commerce/state-sales/').status_code, 302)
        with patch.dict(os.environ, {'ADMIN_PASSWORD':'sandbox-password'}):
            with self.client.session_transaction() as session:
                session['admin_logged_in']=True; session['admin_csrf_token']='admin-token'
            form = {'source':'signed_book','reference':'external-1','state':'FL','merchandise_cents':'1500','transaction_count':'1','sale_date':'2026-01-01'}
            self.assertEqual(self.client.post('/admin/commerce/state-sales/',data=form).status_code, 400)
            self.assertEqual(self.client.post('/admin/commerce/state-sales/',data={**form,'csrf_token':'admin-token'}).status_code, 302)
            page = self.client.get('/admin/commerce/state-sales/')
            self.assertEqual(page.status_code, 200)
            self.assertIn(b'15.00',page.data)

    def test_order_export_includes_more_than_500_and_filters_dates(self):
        import sqlite3
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO customers VALUES ('c','x@example.test','Buyer','{}')")
            db.executemany("INSERT INTO orders VALUES (?, 'c','paid',100,0,0,100,?,?)",[(f'bulk-{i}', '2026-12-01T00:00:00+00:00', '2026-12-01T01:00:00+00:00') for i in range(501)])
        with patch.dict(os.environ, {'ADMIN_PASSWORD':'sandbox-password'}):
            with self.client.session_transaction() as session: session['admin_logged_in']=True
            response=self.client.get('/admin/commerce/orders.csv?start=2026-12-01&end=2026-12-01')
            self.assertEqual(response.status_code,200)
            self.assertEqual(len(response.data.decode().splitlines()),502)
            self.assertEqual(self.client.get('/admin/commerce/orders.csv?start=not-a-date').status_code,400)
            self.assertEqual(len(self.client.get('/admin/commerce/orders.csv?start=2026-12-02').data.decode().splitlines()),1)

    def test_live_disabled_and_signed_book_unchanged(self):
        with patch.dict(site.app.config,{'COOKBOOK_PREORDER_MODE':'live'}):
            self.assertEqual(self.client.get('/books/diabetic-diets-2027/preorder/').status_code,503)
        self.assertEqual(self.client.get('/admin/commerce/products/').status_code,302)
        self.assertEqual(self.client.get('/admin/commerce/orders.csv').status_code,302)
        self.assertEqual(site.DEFAULT_SIGNED_BOOK_PAYMENT_LINK,'https://www.paypal.com/ncp/payment/SLQDNTABMS9JS')
