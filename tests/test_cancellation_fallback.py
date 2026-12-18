import unittest
from unittest.mock import patch
from flask import Flask
from jinja2 import DictLoader
import public_checkout_proxy as proxy

class CancellationFallbackTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, COOKBOOK_PREORDER_MODE='disabled', COOKBOOK_PUBLIC_CHECKOUT_ENABLED=False)
        self.app.jinja_loader = DictLoader({'cookbook_preorder_cancelled_fallback.html': 'Checkout status unconfirmed'})
        self.app.register_blueprint(proxy.bp)
        self.client = self.app.test_client()
    def test_unavailable_get_is_safe_and_post_stays_closed(self):
        response = self.client.get(proxy.PUBLIC_PATH + 'cancelled/')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Checkout status unconfirmed', response.data)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(self.client.post(proxy.PUBLIC_PATH + 'cancelled/').status_code, 503)
    def test_network_failure_has_fallback(self):
        self.app.config['COOKBOOK_PUBLIC_CHECKOUT_ENABLED'] = True
        with patch.dict('os.environ', {'COMMERCE_BRIDGE_TOKEN': 'a' * 64}), patch.object(proxy.requests, 'request', side_effect=proxy.requests.RequestException):
            self.assertEqual(self.client.get(proxy.PUBLIC_PATH + 'cancelled/').status_code, 200)

if __name__ == '__main__': unittest.main()
