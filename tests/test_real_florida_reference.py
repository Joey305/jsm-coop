"""Optional integration test using a locally imported, user-supplied master."""
import os
import re
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo
import app as site
import cookbook_preorders as checkout
import preorder_store as store

@unittest.skipUnless(os.getenv('JSM_TEST_FLORIDA_REFERENCE'), 'Set JSM_TEST_FLORIDA_REFERENCE to the imported 2027 master')
class RealReferenceTest(unittest.TestCase):
    def test_user_supplied_address_through_checkout_and_capture(self):
        ref=os.environ['JSM_TEST_FLORIDA_REFERENCE']
        with tempfile.TemporaryDirectory() as tmp:
            path=str(Path(tmp)/'commerce.sqlite3'); store.initialize(path)
            cfg={'TESTING':True,'SECRET_KEY':'test-secret','SITE_DOMAIN':'https://example.test','COOKBOOK_PREORDER_MODE':'sandbox','JSM_COMMERCE_DB_PATH':path,'FLORIDA_ADDRESS_REFERENCE_DB_PATH':ref,'COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID':'fake','COOKBOOK_SANDBOX_PAYPAL_SECRET':'fake','COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID':'fake','COOKBOOK_US_SHIPPING_CENTS':'795','COOKBOOK_SHIPPING_WINDOW':'January 19–31, 2027'}
            address={'country_code':'US','address_line_1':'7102 NE 100TH AVE','admin_area_2':'GAINESVILLE','admin_area_1':'FL','postal_code':'32609-4663'}
            def provider(cfg,method,url,**kwargs):
                if url=='/v2/checkout/orders': return {'id':'TESTORDER','links':[{'rel':'approve','href':'https://www.sandbox.paypal.com/checkout?token=TESTORDER'}]}
                order=store.orders(path)[0]; unit={'custom_id':order['id'],'shipping':{'name':{'full_name':'Test Buyer'},'address':address}}
                if method=='GET':
                    unit['amount']={'currency_code':'USD','value':checkout.money(order['total_cents'])}
                    return {'id':'TESTORDER','status':'APPROVED','purchase_units':[unit]}
                unit['payments']={'captures':[{'id':'TESTCAPTURE','status':'COMPLETED','amount':{'currency_code':'USD','value':checkout.money(order['total_cents'])}}]}
                return {'id':'TESTORDER','status':'COMPLETED','purchase_units':[unit]}
            simulated_now=datetime(2027,1,20,tzinfo=ZoneInfo('America/New_York'))
            with patch.dict(site.app.config,cfg), patch.object(checkout,'paypal',side_effect=provider), patch('sandbox_tax.datetime') as clock, patch.object(checkout,'current_tax_quote',side_effect=lambda order: order.get('tax_quote',{}).get('version')=='2027'):
                clock.now.return_value=simulated_now
                client=site.app.test_client(); html=client.get('/books/diabetic-diets-2027/preorder/').data
                csrf=re.search(rb'name="csrf_token" value="([^"]+)',html).group(1).decode()
                form={'csrf_token':csrf,'paperback':'1','hardcover':'1','country':'US','name':'Test Buyer','email':'buyer@example.test','line1':'7102 NE 100TH AVE','city':'GAINESVILLE','state':'FL','postal_code':'32609-4663'}
                response=client.post('/books/diabetic-diets-2027/preorder/',data=form)
                self.assertEqual(response.status_code,303)
                self.assertIn(b'83.83',client.get(response.location).data)
                self.assertEqual(client.post(response.location,data={'csrf_token':csrf}).status_code,303)
                self.assertEqual(client.get('/books/diabetic-diets-2027/preorder/approved/?token=TESTORDER').status_code,200)
                self.assertEqual(client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,302)
                order=store.orders(path)[0]
                self.assertEqual((order['status'],order['tax_cents'],order['total_cents']),('paid',585,8383))
                self.assertEqual(order['tax_quote']['jurisdiction'],'Alachua, FL')

@unittest.skipUnless(os.getenv('JSM_TEST_FLORIDA_REFERENCE_2026'), 'Set JSM_TEST_FLORIDA_REFERENCE_2026 to the imported 2026 master')
class Real2026ReferenceTest(unittest.TestCase):
    def test_2026_address_through_checkout_and_capture(self):
        ref=os.environ['JSM_TEST_FLORIDA_REFERENCE_2026']
        with tempfile.TemporaryDirectory() as tmp:
            path=str(Path(tmp)/'commerce.sqlite3'); store.initialize(path)
            cfg={'TESTING':True,'SECRET_KEY':'test-secret','SITE_DOMAIN':'https://example.test','COOKBOOK_PREORDER_MODE':'sandbox','JSM_COMMERCE_DB_PATH':path,'FLORIDA_ADDRESS_REFERENCE_DB_PATH':os.getenv('JSM_TEST_FLORIDA_REFERENCE',''),'FLORIDA_ADDRESS_REFERENCE_2026_DB_PATH':ref,'COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID':'fake','COOKBOOK_SANDBOX_PAYPAL_SECRET':'fake','COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID':'fake','COOKBOOK_US_SHIPPING_CENTS':'795','COOKBOOK_SHIPPING_WINDOW':'January 19–31, 2027'}
            address={'country_code':'US','address_line_1':'7102 NE 100TH AVE','admin_area_2':'GAINESVILLE','admin_area_1':'FL','postal_code':'32609-4663'}
            def provider(cfg,method,url,**kwargs):
                if url=='/v2/checkout/orders': return {'id':'TESTORDER','links':[{'rel':'approve','href':'https://www.sandbox.paypal.com/checkout?token=TESTORDER'}]}
                order=store.orders(path)[0]; unit={'custom_id':order['id'],'shipping':{'name':{'full_name':'Test Buyer'},'address':address}}
                if method=='GET':
                    unit['amount']={'currency_code':'USD','value':checkout.money(order['total_cents'])}
                    return {'id':'TESTORDER','status':'APPROVED','purchase_units':[unit]}
                unit['payments']={'captures':[{'id':'TESTCAPTURE','status':'COMPLETED','amount':{'currency_code':'USD','value':checkout.money(order['total_cents'])}}]}
                return {'id':'TESTORDER','status':'COMPLETED','purchase_units':[unit]}
            simulated_now=datetime(2026,12,13,tzinfo=ZoneInfo('America/New_York'))
            with patch.dict(site.app.config,cfg), patch.object(checkout,'paypal',side_effect=provider), patch('sandbox_tax.datetime') as clock, patch.object(checkout,'current_tax_quote',side_effect=lambda order: order.get('tax_quote',{}).get('version')=='2026'):
                clock.now.return_value=simulated_now
                client=site.app.test_client(); html=client.get('/books/diabetic-diets-2027/preorder/').data
                csrf=re.search(rb'name="csrf_token" value="([^"]+)',html).group(1).decode()
                form={'csrf_token':csrf,'paperback':'1','hardcover':'1','country':'US','name':'Test Buyer','email':'buyer@example.test','line1':'7102 NE 100TH AVE','city':'GAINESVILLE','state':'FL','postal_code':'32609-4663'}
                response=client.post('/books/diabetic-diets-2027/preorder/',data=form)
                self.assertEqual(response.status_code,303)
                self.assertIn(b'83.83',client.get(response.location).data)
                self.assertEqual(client.post(response.location,data={'csrf_token':csrf}).status_code,303)
                self.assertEqual(client.get('/books/diabetic-diets-2027/preorder/approved/?token=TESTORDER').status_code,200)
                self.assertEqual(client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,302)
                order=store.orders(path)[0]
                self.assertEqual((order['status'],order['tax_cents'],order['total_cents']),('paid',585,8383))
                self.assertEqual(order['tax_quote']['address_dataset_effective'],'2026-07-01')
