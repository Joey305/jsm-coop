import unittest
from unittest.mock import patch, Mock
from flask import Flask
from deploy.randy_commerce.funnel_proxy import commerce_proxy

class ProductionProxyTests(unittest.TestCase):
    def setUp(self):
        app=Flask(__name__);app.register_blueprint(commerce_proxy);self.client=app.test_client()
    def test_public_boundary_blocks_private_paths(self):
        with patch('deploy.randy_commerce.funnel_proxy.requests.request') as send:
            for path in ('/cookbook-order/admin/login','/cookbook-order/data/commerce.sqlite3','/cookbook-order/config/paypal.env','/cookbook-order/healthz','/cookbook-order/books/diabetic-diets-2027/preorder-malicious'):
                self.assertEqual(self.client.get(path).status_code,404)
            send.assert_not_called()
    def test_checkout_and_webhook_forward_only_to_staging(self):
        response=Mock(status_code=503,content=b'closed',headers={})
        with patch('deploy.randy_commerce.funnel_proxy.requests.request',return_value=response) as send:
            self.assertEqual(self.client.get('/cookbook-order/books/diabetic-diets-2027/preorder/',headers={'X-Forwarded-Prefix':'/attacker'}).status_code,503)
            self.assertEqual(send.call_args.args[1],'http://127.0.0.1:8801/books/diabetic-diets-2027/preorder/')
            self.assertEqual(send.call_args.kwargs['headers']['X-Forwarded-Prefix'],'/cookbook-order')
            self.assertEqual(self.client.get('/cookbook-order/paypal/cookbooks/webhook/').status_code,404)
            self.assertEqual(self.client.post('/cookbook-order/paypal/cookbooks/webhook/',json={}).status_code,503)
if __name__ == '__main__': unittest.main()
