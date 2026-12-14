import os
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import psycopg
import pytest
import requests
from psycopg import sql

import app as site
import cookbook_preorders as checkout
import preorder_store as store


@pytest.fixture
def database():
    base = os.environ.get('TEST_PREORDER_POSTGRES_URL')
    if not base:
        pytest.skip('Set TEST_PREORDER_POSTGRES_URL to a disposable PostgreSQL database')
    schema = 'test_preorders_' + uuid.uuid4().hex
    with psycopg.connect(base, autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    separator = '&' if '?' in base else '?'
    url = base + separator + 'options=' + quote('-c search_path=' + schema)
    try:
        store.initialize(url)
        yield url
    finally:
        with psycopg.connect(base, autocommit=True) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


@pytest.fixture
def client(database, monkeypatch):
    monkeypatch.setenv('ADMIN_PASSWORD','sandbox-test-password')
    cfg = site.app.config
    values = {'TESTING':True,'SECRET_KEY':'a-test-secret-key', 'SITE_DOMAIN':'https://example.test',
              'COOKBOOK_PREORDER_MODE':'sandbox','COOKBOOK_PREORDER_DATABASE_URL':database,
              'COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID':'sandbox-client','COOKBOOK_SANDBOX_PAYPAL_SECRET':'sandbox-secret','COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID':'sandbox-webhook',
              'COOKBOOK_US_SHIPPING_CENTS':'795','COOKBOOK_CA_SHIPPING_CENTS':'2495','COOKBOOK_CA_ADDITIONAL_CENTS':'500',
              'COOKBOOK_SHIPPING_WINDOW':'January 19–31, 2027'}
    for key,value in values.items():
        monkeypatch.setitem(cfg,key,value)
    return site.app.test_client()


def test_pricing_and_shipping_rules():
    assert store.totals(1,1,'US',795,2495) == (7798,0,7798)
    assert store.totals(0,2,'US',795,2495) == (8998,0,8998)
    assert store.totals(0,2,'CA',795,2495,500) == (8998,2995,11993)
    assert store.totals(1,1,'US',795,None,None) == (7798,0,7798)
    for items in [(0,0,'US'),(-1,0,'US'),(True,0,'US'),(1,0,'GB')]:
        with pytest.raises(ValueError):
            store.totals(*items,795,2495)


def test_reservation_preserves_unit_prices_when_catalog_changes(database, client, monkeypatch):
    order = store.create_reservation(database, 1, 1, 'US', 795, None, 'January 19–31, 2027')
    monkeypatch.setitem(store.PRICES, 'paperback', 9999)
    with site.app.test_request_context():
        body = checkout.paypal_body(order)
    items = body['purchase_units'][0]['items']
    assert [item['unit_amount']['value'] for item in items] == ['32.99', '44.99']
    assert body['purchase_units'][0]['amount']['value'] == '77.98'


def test_us_only_checkout_rejects_canadian_address(client, database, monkeypatch):
    monkeypatch.setitem(site.app.config, 'COOKBOOK_CA_SHIPPING_CENTS', '')
    monkeypatch.setitem(site.app.config, 'COOKBOOK_CA_ADDITIONAL_CENTS', '')
    response = client.get('/books/diabetic-diets-2027/preorder/')
    assert response.status_code == 200
    assert b'value="CA"' not in response.data
    csrf = re.search(rb'name="csrf_token" value="([^"]+)"', response.data).group(1).decode()
    response = client.post('/books/diabetic-diets-2027/preorder/', data={'csrf_token': csrf, 'paperback': '1', 'hardcover': '0', 'country': 'CA'}, follow_redirects=True)
    assert b'United States addresses only' in response.data
    assert not store.orders(database)


def test_reservation_limits_under_simultaneous_orders(database):
    assert store.inventory(database)['hardcover']['limit'] == 25
    assert store.inventory(database)['paperback']['limit'] == 100
    def attempt(_):
        try:
            store.create_reservation(database,0,1,'US',795,2495,'January 19–31, 2027')
            return True
        except store.InventoryError:
            return False
    with ThreadPoolExecutor(max_workers=26) as pool:
        results=list(pool.map(attempt,range(26)))
    assert sum(results) == 25
    assert store.inventory(database)['hardcover']['remaining'] == 0


def test_confirmed_capture_is_idempotent_and_shipping_reduces_on_hand(client,database,monkeypatch):
    calls=[]
    def fake_paypal(cfg,method,path,**kwargs):
        calls.append((method,path))
        if path=='/v2/checkout/orders':
            items = kwargs['body']['purchase_units'][0]['items']
            assert {item['sku'] for item in items} == {'paperback', 'hardcover'}
            assert all(item['image_url'] == 'https://example.test/static/images/cookbooks/diabetic-diets-cover.jpg' for item in items)
            return {'id':'ORDER123','links':[{'rel':'payer-action','href':'https://www.sandbox.paypal.com/checkoutnow?token=ORDER123'}]}
        if method=='GET':
            order=store.orders(database)[0]
            return {'id':order['paypal_order_id'],'status':'APPROVED','purchase_units':[{'custom_id':str(order['id']),'amount':{'currency_code':'USD','value':checkout.money(order['total_cents'])},'shipping':{'name':{'full_name':'Test Buyer'},'address':{'country_code':'US','address_line_1':'1 Test St','admin_area_2':'Miami','admin_area_1':'FL','postal_code':'33032'}}}]}
        order=store.orders(database)[0]
        return {'id':'ORDER123','status':'COMPLETED','purchase_units':[{'custom_id':str(order['id']),
          'shipping':{'name':{'full_name':'Test Buyer'},'address':{'country_code':'US','address_line_1':'1 Test St','admin_area_2':'Miami','admin_area_1':'FL','postal_code':'33032'}},
          'payments':{'captures':[{'id':'CAP123','status':'COMPLETED','amount':{'currency_code':'USD','value':'77.98'}}]}}]}
    monkeypatch.setattr(checkout,'paypal',fake_paypal)
    response=client.get('/books/diabetic-diets-2027/preorder/')
    assert response.status_code==200 and b'SANDBOX TEST' in response.data
    assert response.data.count(b'images/cookbooks/diabetic-diets-cover.webp') == 2
    assert client.get('/static/images/cookbooks/diabetic-diets-cover.jpg').status_code == 200
    csrf=re.search(rb'name="csrf_token" value="([^"]+)"',response.data).group(1).decode()
    response=client.post('/books/diabetic-diets-2027/preorder/',data={'csrf_token':csrf,'paperback':'1','hardcover':'1','country':'US'})
    assert response.status_code==303 and response.location.startswith('https://www.sandbox.paypal.com/')
    assert client.get('/books/diabetic-diets-2027/preorder/approved/?token=ORDER123').status_code==200
    response=client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf})
    assert response.status_code==302
    order=store.orders(database)[0]
    assert order['status']=='paid' and order['total_cents']==7798 and order['buyer']['address']['postal_code']=='33032'
    assert client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code==302
    assert sum(1 for method,path in calls if path.endswith('/capture'))==1
    with pytest.raises(store.InventoryError):
        store.mark_shipped(database,order['id'],'TRACK1')
    store.set_limits(database,100,25,10,5)
    store.mark_shipped(database,order['id'],'TRACK1')
    state=store.inventory(database)
    assert state['paperback']['on_hand']==9 and state['hardcover']['on_hand']==4
    assert state['paperback']['reserved']==1 and state['hardcover']['reserved']==1


def test_uncertain_capture_does_not_release_allocation(client,database,monkeypatch):
    def fake(cfg,method,path,**kwargs):
        if path=='/v2/checkout/orders':
            return {'id':'ORDER2','links':[{'rel':'payer-action','href':'https://www.sandbox.paypal.com/checkoutnow?token=ORDER2'}]}
        if method=='GET':
            order=store.orders(database)[0]
            return {'id':order['paypal_order_id'],'status':'APPROVED','purchase_units':[{'custom_id':str(order['id']),'amount':{'currency_code':'USD','value':checkout.money(order['total_cents'])},'shipping':{'name':{'full_name':'Test Buyer'},'address':{'country_code':'US','address_line_1':'1 Test St','admin_area_2':'Miami','admin_area_1':'FL','postal_code':'33032'}}}]}
        raise requests.Timeout()
    monkeypatch.setattr(checkout,'paypal',fake)
    html=client.get('/books/diabetic-diets-2027/preorder/').data
    csrf=re.search(rb'name="csrf_token" value="([^"]+)"',html).group(1).decode()
    client.post('/books/diabetic-diets-2027/preorder/',data={'csrf_token':csrf,'paperback':'0','hardcover':'1','country':'US'})
    assert client.get('/books/diabetic-diets-2027/preorder/approved/?token=ORDER2').status_code == 200
    assert client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code==409
    assert store.orders(database)[0]['status']=='payment_uncertain'
    assert client.post('/books/diabetic-diets-2027/preorder/cancelled/',data={'csrf_token':csrf}).status_code==409
    assert store.inventory(database)['hardcover']['remaining']==24


def test_checkout_is_disabled_for_live_mode_and_admin_requires_auth(client,monkeypatch):
    assert client.get('/admin/cookbook-preorders/').status_code==302
    monkeypatch.setitem(site.app.config,'COOKBOOK_PREORDER_MODE','live')
    assert client.get('/books/diabetic-diets-2027/preorder/').status_code==503
    with client.session_transaction() as sess:
        sess['admin_logged_in']=True
    assert client.get('/admin/cookbook-preorders/').status_code==200
    assert client.post('/admin/cookbook-preorders/',data={'action':'limits'}).status_code==400


def test_mismatched_approved_amount_never_captures(client,database,monkeypatch):
    capture_calls=[]
    def fake(cfg,method,path,**kwargs):
        if path=='/v2/checkout/orders':
            return {'id':'ORDER3','links':[{'rel':'payer-action','href':'https://www.sandbox.paypal.com/checkoutnow?token=ORDER3'}]}
        if method=='GET':
            order=store.orders(database)[0]
            return {'id':'ORDER3','status':'APPROVED','purchase_units':[{'custom_id':str(order['id']),'amount':{'currency_code':'USD','value':'0.01'},'shipping':{'name':{'full_name':'Test Buyer'},'address':{'country_code':'US','address_line_1':'1 Test St','admin_area_2':'Miami','admin_area_1':'FL','postal_code':'33032'}}}]}
        capture_calls.append(path)
        raise AssertionError('A mismatched amount must never reach capture')
    monkeypatch.setattr(checkout,'paypal',fake)
    html=client.get('/books/diabetic-diets-2027/preorder/').data
    csrf=re.search(rb'name="csrf_token" value="([^"]+)"',html).group(1).decode()
    client.post('/books/diabetic-diets-2027/preorder/',data={'csrf_token':csrf,'paperback':'1','hardcover':'0','country':'US'})
    assert client.post('/books/diabetic-diets-2027/preorder/capture/',data={'csrf_token':csrf}).status_code==409
    assert capture_calls == []
    assert store.inventory(database)['paperback']['remaining']==99


def test_changed_address_after_review_never_captures(client, database, monkeypatch):
    state = {'street': '1 Test St', 'captures': 0}
    def fake(cfg, method, path, **kwargs):
        if path == '/v2/checkout/orders':
            return {'id': 'ORDERADDR', 'links': [{'rel': 'payer-action', 'href': 'https://www.sandbox.paypal.com/checkoutnow?token=ORDERADDR'}]}
        if method == 'GET':
            order = store.orders(database)[0]
            return {'id': 'ORDERADDR', 'status': 'APPROVED', 'purchase_units': [{
                'custom_id': str(order['id']), 'amount': {'currency_code': 'USD', 'value': '40.94'},
                'shipping': {'name': {'full_name': 'Test Buyer'}, 'address': {
                    'address_line_1': state['street'], 'admin_area_2': 'Miami',
                    'admin_area_1': 'FL', 'postal_code': '33032', 'country_code': 'US'}}}]}
        state['captures'] += 1
        raise AssertionError('Changed address must not be captured')
    monkeypatch.setattr(checkout, 'paypal', fake)
    html = client.get('/books/diabetic-diets-2027/preorder/').data
    csrf = re.search(rb'name="csrf_token" value="([^"]+)"', html).group(1).decode()
    client.post('/books/diabetic-diets-2027/preorder/', data={'csrf_token': csrf, 'paperback': '1', 'hardcover': '0', 'country': 'US'})
    review = client.get('/books/diabetic-diets-2027/preorder/approved/?token=ORDERADDR')
    assert review.status_code == 200 and b'1 Test St' in review.data
    state['street'] = '2 Different St'
    assert client.post('/books/diabetic-diets-2027/preorder/capture/', data={'csrf_token': csrf}).status_code == 409
    assert state['captures'] == 0


def test_cancel_requires_csrf_and_provider_confirmation(client,database,monkeypatch):
    state={'status':'CREATED'}
    def fake(cfg,method,path,**kwargs):
        if path=='/v2/checkout/orders':
            return {'id':'ORDER4','links':[{'rel':'payer-action','href':'https://www.sandbox.paypal.com/checkoutnow?token=ORDER4'}]}
        return {'id':'ORDER4','status':state['status']}
    monkeypatch.setattr(checkout,'paypal',fake)
    html=client.get('/books/diabetic-diets-2027/preorder/').data
    csrf=re.search(rb'name="csrf_token" value="([^"]+)"',html).group(1).decode()
    client.post('/books/diabetic-diets-2027/preorder/',data={'csrf_token':csrf,'paperback':'0','hardcover':'1','country':'US'})
    assert client.get('/books/diabetic-diets-2027/preorder/cancelled/').status_code == 200
    assert store.inventory(database)['hardcover']['remaining']==24
    assert client.post('/books/diabetic-diets-2027/preorder/cancelled/').status_code==400
    state['status']='COMPLETED'
    assert client.post('/books/diabetic-diets-2027/preorder/cancelled/',data={'csrf_token':csrf}).status_code==409
    assert store.inventory(database)['hardcover']['remaining']==24
    state['status']='CREATED'
    assert client.post('/books/diabetic-diets-2027/preorder/cancelled/',data={'csrf_token':csrf}).status_code==302
    assert store.inventory(database)['hardcover']['remaining']==25


def test_release_pending_requires_provider_check_and_never_releases_uncertain(database,client,monkeypatch):
    order=store.create_reservation(database,0,1,'US',795,2495,'January 19–31, 2027')
    store.set_checkout(database,order['id'],'ORDER5')
    with site.app.app_context():
        cfg=checkout.settings()
        monkeypatch.setattr(checkout,'paypal',lambda *a,**k: {'id':'ORDER5','status':'COMPLETED'})
        with pytest.raises(ValueError):
            checkout.release_pending_order(cfg,order['id'])
        assert store.inventory(database)['hardcover']['remaining']==24
        monkeypatch.setattr(checkout,'paypal',lambda *a,**k: {'id':'ORDER5','status':'APPROVED'})
        checkout.release_pending_order(cfg,order['id'])
        assert store.inventory(database)['hardcover']['remaining']==25


def test_webhook_requires_provider_verification_and_reconciles_once(database,client,monkeypatch):
    order=store.create_reservation(database,1,0,'US',795,2495,'January 19–31, 2027')
    store.set_checkout(database,order['id'],'ORDER6')
    state={'verified':False}
    def fake(cfg,method,path,**kwargs):
        if 'verify-webhook-signature' in path:
            return {'verification_status':'SUCCESS' if state['verified'] else 'FAILURE'}
        return {'id':'ORDER6','status':'COMPLETED','purchase_units':[{'custom_id':str(order['id']),
          'shipping':{'name':{'full_name':'Test Buyer'},'address':{'country_code':'US','address_line_1':'1 Test St','admin_area_2':'Miami','admin_area_1':'FL','postal_code':'33032'}},
          'payments':{'captures':[{'id':'CAP6','status':'COMPLETED','amount':{'currency_code':'USD','value':'40.94'}}]}}]}
    monkeypatch.setattr(checkout,'paypal',fake)
    event={'event_type':'PAYMENT.CAPTURE.COMPLETED','resource':{'id':'CAP6','supplementary_data':{'related_ids':{'order_id':'ORDER6'}}}}
    assert client.post('/paypal/cookbooks/webhook/',json=event).status_code==400
    assert store.orders(database)[0]['status']=='checkout_ready'
    state['verified']=True
    assert client.post('/paypal/cookbooks/webhook/',json=event).status_code==204
    assert client.post('/paypal/cookbooks/webhook/',json=event).status_code==204
    assert store.orders(database)[0]['status']=='paid'
    assert store.inventory(database)['paperback']['remaining']==99
