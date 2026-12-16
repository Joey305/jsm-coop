import unittest
from unittest.mock import patch
from app import app


class CookbookPageTests(unittest.TestCase):
    def test_cookbook_catalog_and_detail(self):
        client = app.test_client()
        catalog = client.get("/books/")
        assert catalog.status_code == 200
        assert b"/books/diabetic-diets-2027/" in catalog.data
        page = client.get("/books/diabetic-diets-2027/")
        assert page.status_code == 200
        assert b"https://www.amazon.com/dp/B0HV9R8RF3" in page.data
        assert page.data.count(b"Ask about preorders") == 2
        assert b'randy.rove-vernier.ts.net/cookbook-order/' not in page.data
        assert b"Mindful Diabetes does not sell" in page.data
        assert client.get("/books/not-a-book/").status_code == 404
        assert b"/books/diabetic-diets-2027/" in client.get("/sitemap.xml").data
        assert client.get("/book").status_code == 200

    def test_public_checkout_link_requires_explicit_enablement(self):
        with patch.dict(app.config, {'COOKBOOK_PUBLIC_CHECKOUT_ENABLED': True}):
            page = app.test_client().get('/books/diabetic-diets-2027/')
            self.assertEqual(page.data.count(b'randy.rove-vernier.ts.net/cookbook-order/'), 2)
            self.assertIn(b'$80', page.data)


    def test_book_preview_and_companion_workflow(self):
        client = app.test_client()
        page = client.get("/books/diabetic-diets-2027/")
        assert b'id="inside"' in page.data
        assert b'preview-avocado-egg-salad.webp' in page.data
        assert b'preview-breakfast-tostadas.webp' in page.data
        assert b'preview-broccoli-soup.webp' in page.data
        assert b'Log this meal' in page.data
        assert b'View the recipe' in page.data
        assert b'MemoVela is optional' in page.data
        for asset in ("preview-avocado-egg-salad.webp", "preview-breakfast-tostadas.webp", "preview-broccoli-soup.webp"):
            assert client.get("/static/images/cookbooks/" + asset).status_code == 200
        assert client.get("/static/js/cookbooks.js").status_code == 200
