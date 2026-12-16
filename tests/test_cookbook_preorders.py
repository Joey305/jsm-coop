"""Former PostgreSQL preorder regressions, exercised against the SQLite checkout."""
import re
import sqlite3
import unittest
from unittest.mock import patch

import app as site
import cookbook_preorders as checkout
import preorder_store as store
import test_sqlite_checkout as shared


class SQLitePreorderRegressionTests(shared.CheckoutTests):
    def test_pricing_and_unit_price_snapshot(self):
        self.assertEqual(store.totals(1,1,'US',795),(7798,795,8593))
        self.assertEqual(store.totals(0,2,'US',795),(8998,0,8998))
        for items in ((0,0,'US'),(-1,0,'US'),(True,0,'US'),(1,0,'CA')):
            with self.assertRaises(ValueError): store.totals(*items,795)
        customer={'name':'Buyer','email':'x@example.test','address':{'line1':'1 Main','city':'Tampa','state':'FL','postal_code':'33602','country':'US'}}
        order=store.create_cart_reservation(self.path,{'paperback':1,'hardcover':1},customer)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE variants SET price_cents=9999 WHERE sku='paperback'")
        snapshot=store.get_order(self.path,order['id'])
        self.assertEqual(snapshot['paperback_unit_cents'],3299)
        self.assertEqual(snapshot['hardcover_unit_cents'],4499)
        self.assertEqual(snapshot['subtotal_cents'],7798)

    def test_canadian_destination_is_rejected_before_reservation(self):
        html=self.client.get('/books/diabetic-diets-2027/preorder/').data
        self.assertIn(b'<option value="CA">California</option>',html)
        self.assertNotIn(b'<option value="CA">Canada</option>',html)
        csrf=re.search(rb'name="csrf_token" value="([^"]+)',html).group(1).decode()
        self.client.post('/books/diabetic-diets-2027/preorder/',data={**shared.FORM,'country':'CA','csrf_token':csrf})
        self.assertEqual(store.orders(self.path),[])

    def test_mismatched_approval_amount_cannot_capture(self):
        csrf=self.begin()
        order=store.orders(self.path)[0]
        payload={'id':'ORDER123','status':'APPROVED','purchase_units':[{'custom_id':order['id'],'amount':{'currency_code':'USD','value':'0.01'},'shipping':{'name':{'full_name':'Test Buyer'},'address':shared.ADDRESS}}]}
        with patch.object(checkout,'paypal',return_value=payload) as provider:
            self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,409)
            self.assertTrue(all(call.args[1]=='GET' for call in provider.call_args_list))
        self.assertEqual(store.inventory(self.path)['paperback']['remaining'],99)

    def test_cancel_requires_csrf_and_unpaid_provider_confirmation(self):
        csrf=self.begin()
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/cancelled/').status_code,400)
        with patch.object(checkout,'paypal',return_value={'id':'ORDER123','status':'COMPLETED'}):
            self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/cancelled/',data={'csrf_token':csrf}).status_code,409)
        self.assertEqual(store.inventory(self.path)['hardcover']['remaining'],24)
        with patch.object(checkout,'paypal',return_value={'id':'ORDER123','status':'APPROVED'}):
            self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/cancelled/',data={'csrf_token':csrf}).status_code,302)
        self.assertEqual(store.inventory(self.path)['hardcover']['remaining'],25)

    def test_release_requires_provider_confirmation_and_uncertain_is_retained(self):
        csrf=self.begin(); order=store.orders(self.path)[0]
        with site.app.app_context(), patch.object(checkout,'paypal',return_value={'id':'ORDER123','status':'COMPLETED'}):
            with self.assertRaises(ValueError): checkout.release_pending_order(checkout.settings(),order['id'])
        self.simulate_timeout=True
        self.assertEqual(self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code,409)
        with site.app.app_context(), patch.object(checkout,'paypal',return_value={'id':'ORDER123','status':'APPROVED'}):
            with self.assertRaises(ValueError): checkout.release_pending_order(checkout.settings(),order['id'])
        self.assertEqual(store.inventory(self.path)['hardcover']['remaining'],24)

    def test_webhook_requires_signature_and_is_idempotent(self):
        csrf=self.begin(); self.simulate_timeout=True
        self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf})
        order=store.orders(self.path)[0]
        event={'event_type':'PAYMENT.CAPTURE.COMPLETED','resource':{'id':'CAP123','supplementary_data':{'related_ids':{'order_id':'ORDER123'}}}}
        completed={'id':'ORDER123','status':'COMPLETED','purchase_units':[{'custom_id':order['id'],'shipping':{'name':{'full_name':'Test Buyer'},'address':shared.ADDRESS},'payments':{'captures':[{'id':'CAP123','status':'COMPLETED','amount':{'currency_code':'USD','value':'91.95'}}]}}]}
        def provider(cfg,method,path,**kwargs):
            return {'verification_status':'SUCCESS' if verified[0] else 'FAILURE'} if 'verify-webhook' in path else completed
        verified=[False]
        with patch.object(checkout,'paypal',side_effect=provider):
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/',json=event).status_code,400)
            self.assertEqual(store.orders(self.path)[0]['status'],'payment_uncertain')
            verified[0]=True
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/',json=event).status_code,204)
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/',json=event).status_code,204)
        self.assertEqual(store.orders(self.path)[0]['status'],'paid')
        self.assertEqual(store.inventory(self.path)['paperback']['remaining'],99)

    def test_verified_reversal_is_not_silently_acknowledged(self):
        event = {'event_type': 'PAYMENT.CAPTURE.REVERSED', 'resource': {}}
        with patch.object(checkout, 'paypal', return_value={'verification_status': 'SUCCESS'}):
            self.assertEqual(self.client.post('/paypal/cookbooks/webhook/', json=event).status_code, 503)

    def test_shipment_requires_stock_and_decrements_it(self):
        csrf=self.begin()
        self.client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf})
        order=store.orders(self.path)[0]
        with self.assertRaises(store.InventoryError): store.mark_shipped(self.path,order['id'],'TRACK1')
        store.set_limits(self.path,100,25,10,5)
        store.mark_shipped(self.path,order['id'],'TRACK1')
        self.assertEqual(store.inventory(self.path)['paperback']['on_hand'],9)
        self.assertEqual(store.inventory(self.path)['hardcover']['on_hand'],4)
        self.assertEqual(store.inventory(self.path)['paperback']['reserved'],1)
