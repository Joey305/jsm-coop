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
        self.config=patch.dict(site.app.config, {'TESTING':True,'SECRET_KEY':'test-secret','SITE_DOMAIN':'https://example.test','COOKBOOK_PREORDER_MODE':'sandbox','JSM_COMMERCE_DB_PATH':self.path,'COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID':'fake','COOKBOOK_SANDBOX_PAYPAL_SECRET':'fake','COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID':'fake','COOKBOOK_US_SHIPPING_CENTS':'795','COOKBOOK_SHIPPING_WINDOW':'January 19–31, 2027'})
        self.config.start()
        self.client=site.app.test_client()
        self.calls=[]
        self.fail=False
        self.patcher=patch.object(checkout,'paypal',side_effect=self.paypal)
        self.patcher.start()
    def tearDown(self):
        self.patcher.stop(); self.config.stop(); self.temp.cleanup()
    def paypal(self,cfg,method,path,**kwargs):
        self.calls.append((method,path))
        if path=='/v2/checkout/orders':
            return {'id':'ORDER123','links':[{'rel':'approve','href':'https://www.sandbox.paypal.com/checkoutnow?token=ORDER123'}]}
        if path.endswith('/refund'):
            return {'id':'REF123','status':'COMPLETED','amount':{'currency_code':'USD','value':'77.98'}}
        order=store.orders(self.path)[0]
        unit={'custom_id':order['id'],'shipping':{'name':{'full_name':'Test Buyer'},'address':ADDRESS}}
        if method=='GET':
            unit['amount']={'currency_code':'USD','value':'77.98'}
            return {'id':'ORDER123','status':'APPROVED','purchase_units':[unit]}
        if self.fail: raise requests.Timeout()
        unit['payments']={'captures':[{'id':'CAP123','status':'COMPLETED','amount':{'currency_code':'USD','value':'77.98'}}]}
        return {'id':'ORDER123','status':'COMPLETED','purchase_units':[unit]}
    def begin(self):
        response=self.client.get('/books/diabetic-diets-2027/preorder/')
        self.assertEqual(response.status_code,200)
        csrf=re.search(rb'name="csrf_token" value="([^"]+)',response.data).group(1).decode()
        response=self.client.post('/books/diabetic-diets-2027/preorder/',data={**FORM,'csrf_token':csrf})
        self.assertEqual(response.status_code,303)
        self.assertEqual(store.orders(self.path)[0]['status'],'pending')
        self.assertEqual(self.client.get('/books/diabetic-diets-2027/preorder/approved/?token=ORDER123').status_code,200)
        return csrf
    def test_checkout_capture_and_restart(self):
        csrf=self.begin()
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,302)
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,302)
        self.assertEqual(sum(path.endswith('/capture') for _,path in self.calls),1)
        store.initialize(self.path)
        order=store.orders(self.path)[0]
        self.assertEqual((order['status'],order['total_cents'],order['buyer']['address']['postal_code']),('paid',7798,'33032'))
        self.assertEqual(store.inventory(self.path)['hardcover']['remaining'],24)
        result=subprocess.run([sys.executable, '-c', 'import preorder_store,sys; print(preorder_store.get_order(sys.argv[1],sys.argv[2])["status"])', self.path, order['id']], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), 'paid')
        with patch.dict(os.environ, {'ADMIN_PASSWORD':'sandbox-password'}):
            with self.client.session_transaction() as session:
                session['admin_logged_in']=True
            admin=self.client.get('/admin/cookbook-preorders/')
            self.assertEqual(admin.status_code,200)
            self.assertIn(order['id'].encode(),admin.data)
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

    def test_timeout_retains_allocation(self):
        csrf=self.begin(); self.fail=True
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,409)
        self.assertEqual(store.orders(self.path)[0]['status'],'payment_uncertain')
        self.assertEqual(store.inventory(self.path)['hardcover']['remaining'],24)
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/cancelled/',data={'csrf_token':csrf}).status_code,409)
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

    def test_live_disabled_and_signed_book_unchanged(self):
        with patch.dict(site.app.config,{'COOKBOOK_PREORDER_MODE':'live'}):
            self.assertEqual(self.client.get('/books/diabetic-diets-2027/preorder/').status_code,503)
        self.assertEqual(site.DEFAULT_SIGNED_BOOK_PAYMENT_LINK,'https://www.paypal.com/ncp/payment/SLQDNTABMS9JS')
