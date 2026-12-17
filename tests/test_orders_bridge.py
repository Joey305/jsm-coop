import os
import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import app as site
import cookbook_preorders as checkout
from deploy.randy_commerce.init_production_staging import initialize
from deploy.randy_commerce import production_staging_wsgi
from werkzeug.test import Client
from werkzeug.wrappers import Response

TOKEN = 'a' * 64


class OrdersBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name) / 'production'
        initialize(base)
        self.config = patch.dict(site.app.config, {'TESTING': True, 'SECRET_KEY': 'test-secret',
            'COOKBOOK_PREORDER_MODE': 'production', 'JSM_COMMERCE_DB_PATH': str(base / 'data' / 'commerce.sqlite3')})
        self.env = patch.dict(os.environ, {'COMMERCE_BRIDGE_TOKEN': TOKEN})
        self.ready = patch.object(checkout, 'provider_ready', return_value=True)
        self.config.start(); self.env.start(); self.ready.start()
        self.client = site.app.test_client()

    def tearDown(self):
        self.ready.stop(); self.env.stop(); self.config.stop(); self.tmp.cleanup()

    def test_bridge_rejects_missing_or_wrong_token(self):
        for headers in ({}, {'Authorization': 'Bearer wrong'}):
            self.assertEqual(self.client.get('/internal/commerce/orders/', headers=headers).status_code, 404)
            self.assertEqual(self.client.post('/internal/commerce/login-attempt/', headers=headers).status_code, 404)

    def test_authenticated_orders_and_bad_actions(self):
        headers = {'Authorization': 'Bearer ' + TOKEN}
        result = self.client.get('/internal/commerce/orders/', headers=headers)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json['orders'], [])
        self.assertEqual(result.headers['Cache-Control'], 'no-store')
        for body in ({'action': 'limits'}, {'action': 'refund', 'order_id': 'invalid'},
                     {'action': 'partial_refund', 'order_id': 'c89e3c68-50ac-4cfd-9477-d622b4cddd91', 'request_key': 'bad'}):
            self.assertEqual(self.client.post('/internal/commerce/orders/', headers=headers, json=body).status_code, 400)

    def test_login_attempts_are_persistent_and_limited(self):
        headers = {'Authorization': 'Bearer ' + TOKEN}
        for _ in range(10):
            self.assertEqual(self.client.post('/internal/commerce/login-attempt/', headers=headers).status_code, 204)
        self.assertEqual(self.client.post('/internal/commerce/login-attempt/', headers=headers).status_code, 429)

    def test_email_code_is_one_use(self):
        headers = {'Authorization': 'Bearer ' + TOKEN}
        payload = {'action': 'create', 'id': 'b' * 64, 'digest': 'c' * 64}
        self.assertEqual(self.client.post('/internal/commerce/login-code/', headers=headers, json=payload).status_code, 204)
        self.assertEqual(self.client.post('/internal/commerce/login-code/', headers=headers, json={**payload, 'action': 'verify', 'digest': 'd' * 64}).status_code, 401)
        self.assertEqual(self.client.post('/internal/commerce/login-code/', headers=headers, json={**payload, 'action': 'verify'}).status_code, 204)
        self.assertEqual(self.client.post('/internal/commerce/login-code/', headers=headers, json={**payload, 'action': 'verify'}).status_code, 401)

    def test_public_boundary_exposes_only_the_two_authenticated_endpoints(self):
        client = Client(production_staging_wsgi.application, Response)
        self.assertEqual(client.get('/internal/commerce/orders/').status_code, 404)
        self.assertEqual(client.get('/internal/commerce/other/').status_code, 404)
        self.assertEqual(client.get('/admin/cookbook-preorders/').status_code, 404)

    def test_orders_page_requires_login(self):
        self.assertEqual(self.client.get('/admin/orders/').status_code, 302)
        with self.client.session_transaction() as session:
            session['admin_logged_in'] = True
        self.assertEqual(self.client.get('/admin/orders/').status_code, 302)

    def test_ship_routes_to_existing_fulfillment_logic(self):
        headers = {'Authorization': 'Bearer ' + TOKEN}
        order_id = 'c89e3c68-50ac-4cfd-9477-d622b4cddd91'
        with patch.object(checkout.store, 'mark_shipped') as ship:
            result = self.client.post('/internal/commerce/orders/', headers=headers,
                json={'action': 'ship', 'order_id': order_id, 'carrier': 'USPS', 'tracking': 'TEST'})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json['messages'][0][0], 'success')
        ship.assert_called_once_with(str(Path(self.tmp.name) / 'production' / 'data' / 'commerce.sqlite3'), order_id, 'TEST', 'USPS')

    def test_pause_requires_explicit_action_and_excludes_alaska(self):
        headers = {'Authorization': 'Bearer ' + TOKEN}
        for state,level in (('CA','1'),('AK','1'),('CA','0')):
            result=self.client.post('/internal/commerce/orders/',headers=headers,json={'action':'state_pause','state':state,'paused':level})
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json['messages'][0][0], 'error' if state=='AK' else 'success')
        db=sqlite3.connect(str(Path(self.tmp.name)/'production'/'data'/'commerce.sqlite3'))
        self.assertEqual(db.execute("select value from commerce_settings where key='nexus_pause:CA'").fetchone()[0],0)
        self.assertIsNone(db.execute("select value from commerce_settings where key='nexus_pause:AK'").fetchone())

    def test_heroku_orders_requires_csrf_and_does_not_retry(self):
        with patch.dict(os.environ, {'ADMIN_PASSWORD': 'x' * 24, 'ADMIN_EMAIL': 'owner@example.test'}), patch.dict(site.app.config, {'SESSION_COOKIE_SECURE': True}):
            with self.client.session_transaction() as session:
                session['admin_logged_in'] = True
                session['admin_mfa_verified'] = True
                session['admin_csrf_token'] = 'csrf'
            with patch.object(site.requests, 'post', side_effect=site.requests.Timeout()) as post:
                self.assertEqual(self.client.post('/admin/orders/', data={'action': 'refund'}).status_code, 400)
                result = self.client.post('/admin/orders/', data={'action': 'refund', 'csrf_token': 'csrf',
                    'order_id': 'c89e3c68-50ac-4cfd-9477-d622b4cddd91'})
                self.assertEqual(result.status_code, 302)
                self.assertEqual(post.call_count, 1)

    def test_dashboard_renders_order_and_actions(self):
        order = {'id': 'c89e3c68-50ac-4cfd-9477-d622b4cddd91', 'status': 'paid',
            'created_at': '2026-12-16T22:14:19Z', 'name': 'Test Buyer', 'email': 'buyer@example.test',
            'items': [{'quantity': 1, 'product_name': 'Book', 'variant_name': 'Paperback'}],
            'total_cents': 4381, 'tax_cents': 287, 'shipping_window': 'January', 'buyer': None}
        result = Mock(status_code=200)
        result.json.return_value = {'orders': [order], 'inventory': {'paperback': {'reserved': 1, 'remaining': 99},
            'hardcover': {'reserved': 0, 'remaining': 25}}}
        with patch.dict(os.environ, {'ADMIN_PASSWORD': 'x' * 24, 'ADMIN_EMAIL': 'owner@example.test'}), patch.dict(site.app.config, {'SESSION_COOKIE_SECURE': True}):
            with self.client.session_transaction() as session:
                session['admin_logged_in'] = True
                session['admin_mfa_verified'] = True
            with patch.object(site.requests, 'get', return_value=result):
                page = self.client.get('/admin/orders/')
        self.assertEqual(page.status_code, 200)
        for text in (b'Test Buyer', b'43.81', b'Mark shipped', b'Issue full live PayPal refund'):
            self.assertIn(text, page.data)

    def test_orders_read_retries_transient_timeout(self):
        response = Mock(status_code=200)
        response.json.return_value = {'orders': [], 'inventory': {'paperback': {'reserved': 0, 'remaining': 100},
            'hardcover': {'reserved': 0, 'remaining': 25}}}
        with patch.dict(os.environ, {'ADMIN_EMAIL': 'owner@example.test'}), patch.dict(site.app.config, {'SESSION_COOKIE_SECURE': True}):
            with self.client.session_transaction() as session:
                session['admin_logged_in'] = True
                session['admin_mfa_verified'] = True
            with patch.object(site.requests, 'get', side_effect=[site.requests.Timeout(), response]) as get:
                page = self.client.get('/admin/orders/')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(get.call_count, 2)

    def test_pending_refund_shows_status_and_disables_duplicate_actions(self):
        order = {'id':'c89e3c68-50ac-4cfd-9477-d622b4cddd91','status':'paid','created_at':'2026-12-16',
            'name':'Test','email':'test@example.test','items':[],'total_cents':4381,'tax_cents':287,
            'shipping_window':'January','buyer':None,'refund':{'status':'pending','provider_refund_id':'REF123'}}
        response=Mock(status_code=200)
        response.json.return_value={'orders':[order],'inventory':{'paperback':{'reserved':1,'remaining':99},'hardcover':{'reserved':0,'remaining':25}}}
        with patch.dict(os.environ, {'ADMIN_EMAIL':'owner@example.test'}), patch.dict(site.app.config, {'SESSION_COOKIE_SECURE':True}):
            with self.client.session_transaction() as session:
                session['admin_logged_in']=True; session['admin_mfa_verified']=True
            with patch.object(site.requests,'get',return_value=response): page=self.client.get('/admin/orders/')
        self.assertEqual(page.status_code,200)
        self.assertIn(b'Refund pending with PayPal',page.data)
        self.assertIn(b'Check refund status',page.data)
        self.assertNotIn(b'Issue full live PayPal refund',page.data)
        self.assertNotIn(b'Mark shipped',page.data)

    def test_email_login_requires_authorized_email_and_valid_code(self):
        response = Mock(status_code=204)
        smtp = MagicMock()
        smtp.__enter__.return_value = smtp
        env = {'ADMIN_USERNAME': 'owner', 'ADMIN_PASSWORD': '1234', 'ADMIN_EMAIL': 'owner@example.test',
            'COMMERCE_MAIL_FROM': 'books@example.test', 'COMMERCE_SMTP_HOST': 'smtp.example.test',
            'COMMERCE_SMTP_PORT': '587', 'COMMERCE_SMTP_USERNAME': 'smtp-user', 'COMMERCE_SMTP_PASSWORD': 'smtp-secret'}
        with patch.dict(os.environ, env), patch.dict(site.app.config, {'COOKBOOK_PREORDER_MODE': 'disabled', 'SESSION_COOKIE_SECURE': True}), \
                patch.object(site.requests, 'post', return_value=response) as post, \
                patch.object(site.smtplib, 'SMTP', return_value=smtp), patch.object(site.secrets, 'randbelow', return_value=123456):
            page = self.client.get('/admin/login')
            csrf = re.search(rb'name="csrf_token" value="([^"]+)', page.data).group(1).decode()
            self.assertIn(b'name="admin_email"', page.data)
            self.assertNotIn(b'name="password"', page.data)
            result = self.client.post('/admin/login', data={'admin_email': 'owner@example.test', 'csrf_token': csrf})
            self.assertEqual(result.status_code, 302)
            self.assertIn('123456', smtp.send_message.call_args.args[0].get_content())
            with self.client.session_transaction() as session:
                self.assertNotIn('admin_logged_in', session)
            page = self.client.get('/admin/login')
            csrf = re.search(rb'name="csrf_token" value="([^"]+)', page.data).group(1).decode()
            result = self.client.post('/admin/login', data={'login_code': '123456', 'csrf_token': csrf})
            self.assertEqual(result.status_code, 302)
            with self.client.session_transaction() as session:
                self.assertTrue(session['admin_mfa_verified'])
            self.assertEqual(post.call_count, 4)

    def test_unknown_email_receives_no_code(self):
        with patch.dict(os.environ, {'ADMIN_EMAIL': 'owner@example.test'}), \
                patch.dict(site.app.config, {'COOKBOOK_PREORDER_MODE': 'disabled', 'SESSION_COOKIE_SECURE': True}), \
                patch.object(site.requests, 'post', return_value=Mock(status_code=204)), \
                patch.object(site.smtplib, 'SMTP') as smtp:
            page = self.client.get('/admin/login')
            csrf = re.search(rb'name="csrf_token" value="([^"]+)', page.data).group(1).decode()
            result = self.client.post('/admin/login', data={'admin_email': 'wrong@example.test', 'csrf_token': csrf})
            self.assertEqual(result.status_code, 302)
            smtp.assert_not_called()
            with self.client.session_transaction() as session:
                self.assertNotIn('admin_logged_in', session)


if __name__ == '__main__':
    unittest.main()
