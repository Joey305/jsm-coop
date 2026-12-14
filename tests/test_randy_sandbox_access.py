import base64
import os
import unittest
from unittest.mock import patch
from werkzeug.test import Client
from werkzeug.wrappers import Response
from app import app
_original_wsgi = app.wsgi_app
_original_cookie_name = app.config['SESSION_COOKIE_NAME']
_original_cookie_path = app.config['SESSION_COOKIE_PATH']
from deploy.randy_commerce.wsgi import restricted
app.wsgi_app = _original_wsgi
app.config['SESSION_COOKIE_NAME'] = _original_cookie_name
app.config['SESSION_COOKIE_PATH'] = _original_cookie_path


class SandboxAccessTests(unittest.TestCase):
    def test_routes_are_restricted_and_webhook_passes_to_app(self):
        client = Client(restricted, Response)
        auth = 'Basic ' + base64.b64encode(b'tester:secret').decode()
        with patch.dict(os.environ, {'COMMERCE_TEST_USER': 'tester', 'COMMERCE_TEST_PASSWORD': 'secret'}):
            self.assertEqual(client.get('/books/diabetic-diets-2027/preorder/').status_code, 401)
            self.assertEqual(client.get('/admin/cookbook-preorders/', headers={'Authorization': auth}).status_code, 404)
            self.assertEqual(client.get('/data/commerce.sqlite3', headers={'Authorization': auth}).status_code, 404)
            self.assertNotEqual(client.post('/paypal/cookbooks/webhook/').status_code, 401)
            odd = 'Basic ' + base64.b64encode('é:secret'.encode()).decode()
            self.assertEqual(client.get('/books/diabetic-diets-2027/preorder/', headers={'Authorization': odd}).status_code, 401)
