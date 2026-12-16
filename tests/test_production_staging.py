import unittest
import base64
import hashlib
from unittest.mock import patch
import deploy.randy_commerce.production_staging_wsgi as staging
from werkzeug.test import Client
from werkzeug.wrappers import Response
from deploy.randy_commerce.production_staging_wsgi import application


class ProductionStagingTests(unittest.TestCase):
    def test_all_storefront_and_admin_routes_fail_closed(self):
        client = Client(application, Response)
        self.assertEqual(client.get('/healthz').status_code, 200)
        self.assertEqual(client.get('/admin/cookbook-preorders/').status_code, 404)
        for path in ('/', '/books/diabetic-diets-2027/preorder/', '/paypal/cookbooks/webhook/'):
            for method in ('GET', 'POST'):
                self.assertEqual(client.open(path, method=method).status_code, 503)

    def test_webhooks_and_existing_orders_survive_purchase_shutdown(self):
        client=Client(application,Response)
        def backend(environ,start_response):
            start_response('204 No Content',[]);return [b'']
        with patch.object(staging.checkout,'settings',return_value={'mode':'production'}), \
             patch.object(staging.checkout,'provider_ready',return_value=True), \
             patch.object(staging.checkout,'ready',return_value=False), \
             patch.object(staging,'backend',side_effect=backend):
            self.assertEqual(client.get('/books/diabetic-diets-2027/preorder/').status_code,503)
            self.assertEqual(client.post('/paypal/cookbooks/webhook/').status_code,204)
            self.assertEqual(client.get('/books/diabetic-diets-2027/preorder/complete/').status_code,204)
            self.assertEqual(client.get('/admin/login').status_code,404)

    def test_controlled_checkout_requires_owner_secret_but_webhook_does_not(self):
        client = Client(application, Response)
        password = 'test-password-' * 4
        header = 'Basic ' + base64.b64encode(('owner:' + password).encode()).decode()
        def backend(environ, start_response):
            start_response('204 No Content', []); return [b'']
        with patch.object(staging.checkout, 'settings', return_value={'mode':'production','controlled_test':True}), \
             patch.object(staging.checkout, 'provider_ready', return_value=True), \
             patch.object(staging.checkout, 'ready', return_value=True), \
             patch.dict(staging.app.config, {'COOKBOOK_CONTROLLED_PASSWORD_SHA256':hashlib.sha256(password.encode()).hexdigest()}), \
             patch.object(staging, 'backend', side_effect=backend):
            url = '/books/diabetic-diets-2027/preorder/'
            self.assertEqual(client.get(url).status_code, 401)
            self.assertEqual(client.get(url, headers={'Authorization': header}).status_code, 204)
            self.assertEqual(client.post('/paypal/cookbooks/webhook/').status_code, 204)
            with patch.dict(staging.app.config, {'COOKBOOK_CONTROLLED_PASSWORD_SHA256':''}):
                self.assertEqual(client.get(url, headers={'Authorization': header}).status_code, 401)


if __name__ == '__main__': unittest.main()
