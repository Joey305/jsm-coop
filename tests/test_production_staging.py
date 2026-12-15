import unittest
from werkzeug.test import Client
from werkzeug.wrappers import Response
from deploy.randy_commerce.production_staging_wsgi import application


class ProductionStagingTests(unittest.TestCase):
    def test_all_storefront_and_admin_routes_fail_closed(self):
        client = Client(application, Response)
        self.assertEqual(client.get('/healthz').status_code, 200)
        for path in ('/', '/books/diabetic-diets-2027/preorder/', '/admin/cookbook-preorders/', '/paypal/cookbooks/webhook/'):
            for method in ('GET', 'POST'):
                self.assertEqual(client.open(path, method=method).status_code, 503)


if __name__ == '__main__': unittest.main()
