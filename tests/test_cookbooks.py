from app import app


def test_cookbook_catalog_and_detail():
    client = app.test_client()
    catalog = client.get("/books/")
    assert catalog.status_code == 200
    assert b"/books/diabetic-diets-2027/" in catalog.data
    page = client.get("/books/diabetic-diets-2027/")
    assert page.status_code == 200
    assert b"https://www.amazon.com/dp/B0HV9R8RF3" in page.data
    assert page.data.count(b"Link coming soon") == 2
    assert b"Mindful Diabetes does not sell" in page.data
    assert client.get("/books/not-a-book/").status_code == 404
    assert b"/books/diabetic-diets-2027/" in client.get("/sitemap.xml").data
    assert client.get("/book").status_code == 200
