"""Sandbox-only cookbook checkout. Production remains unavailable by design."""
import base64
import functools
import csv
import io
import json
import os
import re
import secrets
from urllib.parse import urlparse

import sqlite3
import requests
from flask import Blueprint, Response, abort, current_app, flash, get_flashed_messages, jsonify, redirect, render_template, request, session, stream_with_context, url_for

import preorder_store as store
import sandbox_tax
import production_tax

bp = Blueprint('cookbook_preorders', __name__)
API = 'https://api-m.sandbox.paypal.com'

US_STATES = tuple(zip(
    'AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.split(),
    ('Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|District of Columbia|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming').split('|')
))

# Non-Florida destinations require an individual no-collection review and the
# reservation layer enforces a conservative per-state transaction hold.
PUBLIC_NO_SALES_TAX_STATES = frozenset(code for code, _ in US_STATES if code != 'FL')


def settings():
    config = current_app.config
    def cents(name):
        value = str(config.get(name, '')).strip()
        return int(value) if value.isdigit() else None
    mode = config.get('COOKBOOK_PREORDER_MODE', 'disabled')
    prefix = 'COOKBOOK_LIVE_PAYPAL_' if mode == 'production' else 'COOKBOOK_SANDBOX_PAYPAL_'
    return {
        'mode': mode,
        'database': config.get('JSM_COMMERCE_DB_PATH', ''),
        'client': config.get(prefix + 'CLIENT_ID', ''),
        'secret': config.get(prefix + 'SECRET', ''),
        'webhook_id': config.get(prefix + 'WEBHOOK_ID', ''),
        'merchant_id': config.get('COOKBOOK_LIVE_MERCHANT_ID', '') if mode == 'production' else '',
        'release_qualified': config.get('COOKBOOK_PRODUCTION_RELEASE_QUALIFIED', '') == '1',
        'purchase_gate_file': config.get('COOKBOOK_PRODUCTION_GATE_FILE', ''),
        'controlled_test': config.get('COOKBOOK_CONTROLLED_TEST', '') == '1',
        'public_county': config.get('COOKBOOK_PUBLIC_FL_COUNTY', '').strip(),
        'us_shipping': cents('COOKBOOK_US_SHIPPING_CENTS'),
        'ca_shipping': cents('COOKBOOK_CA_SHIPPING_CENTS'),
        'ca_additional': cents('COOKBOOK_CA_ADDITIONAL_CENTS'),
        'window': config.get('COOKBOOK_SHIPPING_WINDOW', '').strip(),
    }


def provider_ready(cfg):
    """Provider reconciliation may remain available when new purchases are disabled."""
    if (cfg['mode'] not in ('sandbox', 'production') or not os.path.isabs(cfg['database'])
            or not os.path.isfile(cfg['database'])
            or not all(cfg.get(k) for k in ('client','secret','webhook_id'))
            or not current_app.secret_key or current_app.secret_key == 'dev-change-me'):
        return False
    try:
        from pathlib import Path
        with sqlite3.connect(Path(cfg['database']).resolve().as_uri()+'?mode=ro', uri=True) as db:
            marked = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deployment_identity'").fetchone()
            marker = db.execute('SELECT environment FROM deployment_identity').fetchone() if marked else None
            production = bool(marker and marker[0] == 'production')
        if (cfg['mode'] == 'production') != production: return False
    except sqlite3.Error:
        return False
    return cfg['mode'] != 'production' or bool(re.fullmatch(r'[A-Za-z0-9]{1,40}', cfg.get('merchant_id', '')))


def production_purchase_gate(path):
    """Read the explicit owner gate on every request; absence fails closed."""
    import stat
    if not path or not os.path.isabs(path) or not hasattr(os, 'O_NOFOLLOW'): return False
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                return False
            return os.read(fd, 32) == b'enabled\n'
        finally:
            os.close(fd)
    except OSError:
        return False


def ready(cfg):
    if not provider_ready(cfg) or not cfg.get('window') or cfg.get('us_shipping') is None:
        return False
    if cfg['mode'] == 'sandbox': return True
    if not cfg.get('controlled_test') and cfg.get('public_county') not in ('Miami-Dade','ALL'): return False
    return cfg['mode'] == 'production' and cfg.get('release_qualified') is True and production_purchase_gate(cfg.get('purchase_gate_file', ''))


@bp.app_context_processor
def commerce_template_context():
    return {'commerce_sandbox': current_app.config.get('COOKBOOK_PREORDER_MODE') != 'production'}


def csrf_token():
    return session.setdefault('cookbook_csrf', secrets.token_urlsafe(32))


def csrf_check():
    value = request.form.get('csrf_token', '')
    expected = session.get('cookbook_csrf', '')
    if not expected or not secrets.compare_digest(value, expected):
        abort(400)


def money(cents):
    return '—' if cents is None else f'{cents // 100}.{cents % 100:02d}'


def paypal_api_base(cfg):
    if cfg.get('mode') == 'sandbox': return API
    if cfg.get('mode') == 'production': return 'https://api-m.paypal.com'
    raise ValueError('Unknown PayPal environment')


def token(cfg):
    response = requests.post(paypal_api_base(cfg) + '/v1/oauth2/token', auth=(cfg['client'], cfg['secret']), data={'grant_type': 'client_credentials'}, timeout=15)
    response.raise_for_status()
    return response.json()['access_token']


def paypal(cfg, method, path, *, body=None, request_id=None):
    headers = {'Authorization': 'Bearer ' + token(cfg), 'Content-Type': 'application/json', 'Prefer': 'return=representation'}
    if request_id:
        headers['PayPal-Request-Id'] = request_id
    response = requests.request(method, paypal_api_base(cfg) + path, headers=headers, json=body, timeout=25)
    response.raise_for_status()
    return response.json()


def paypal_body(order, cfg=None):
    if order.get('tax_cents') is None or order.get('total_cents') is None or not order.get('tax_quote'):
        raise ValueError('A locked tax quote is required')
    items=[]
    cover_url = current_app.config['SITE_DOMAIN'].rstrip('/') + url_for('static', filename='images/cookbooks/diabetic-diets-cover.jpg')
    for item in order['items']:
        entry={'name':(item['product_name']+' '+item['variant_name'])[:127], 'sku':item['sku'], 'quantity':str(item['quantity']), 'category':'PHYSICAL_GOODS', 'unit_amount':{'currency_code':'USD','value':money(item['unit_cents'])}}
        if item['sku'] in ('paperback','hardcover'):
            entry['image_url']=cover_url
        items.append(entry)
    address = order['address']
    paypal_address = {'address_line_1': address['line1'], 'admin_area_2': address['city'],
                      'admin_area_1': address['state'], 'postal_code': address['postal_code'],
                      'country_code': address['country'].upper()}
    if address.get('line2'): paypal_address['address_line_2'] = address['line2']
    cfg = cfg or {'mode': 'sandbox'}
    unit_payee = {'payee': {'merchant_id': cfg['merchant_id']}} if cfg.get('mode') == 'production' and cfg.get('merchant_id') else {}
    if cfg.get('mode') == 'production' and not unit_payee: raise ValueError('Expected merchant is not configured')
    return {
        'intent': 'CAPTURE',
        'purchase_units': [{'reference_id':str(order['id']), 'custom_id':str(order['id']), 'description': 'JSM Cooperative order' if cfg.get('mode') == 'production' else 'JSM Cooperative sandbox order', 'items':items, **unit_payee,
            'shipping': {'name': {'full_name': order['name']}, 'address': paypal_address},
            'amount': {'currency_code':'USD','value':money(order['total_cents']), 'breakdown': {
                'item_total':{'currency_code':'USD','value':money(order['subtotal_cents'])},
                'shipping':{'currency_code':'USD','value':money(order['shipping_cents'])},
                'tax_total':{'currency_code':'USD','value':money(order['tax_cents'])}}}}],
        'payment_source': {'paypal': {'experience_context': {
            'user_action':'CONTINUE', 'shipping_preference':'SET_PROVIDED_ADDRESS',
            'return_url':current_app.config['SITE_DOMAIN'].rstrip('/') + url_for('cookbook_preorders.approved'),
            'cancel_url':current_app.config['SITE_DOMAIN'].rstrip('/') + url_for('cookbook_preorders.cancelled')}}},
    }


def approval_link(payload, cfg=None):
    mode = (cfg or {}).get('mode', 'sandbox')
    allowed = ('www.sandbox.paypal.com', 'sandbox.paypal.com') if mode == 'sandbox' else ('www.paypal.com', 'paypal.com') if mode == 'production' else ()
    for link in payload.get('links', []):
        if link.get('rel') in ('payer-action', 'approve'):
            url=link.get('href',''); parsed=urlparse(url)
            if parsed.scheme == 'https' and parsed.hostname in allowed:
                return url
    raise ValueError('PayPal did not provide an approved link')


def owned_order(cfg):
    order_id=session.get('cookbook_order_id')
    if not order_id:
        abort(404)
    row = store.get_order(cfg['database'], order_id)
    if not row:
        abort(404)
    return row


def current_tax_quote(order):
    quote = order.get('tax_quote') or {}
    state = order.get('address', {}).get('state', '').strip().upper()
    if current_app.config.get('COOKBOOK_PREORDER_MODE') == 'production':
        try:
            cfg = settings()
            with store.closing(store.connect(cfg['database'])) as db:
                review = db.execute('SELECT policy,reviewed_at FROM jurisdiction_reviews WHERE state=?', (state,)).fetchone()
            required = 'collect_florida' if state == 'FL' else 'no_collection'
            if not review or review['policy'] != required or review['reviewed_at'] != quote.get('review_date'):
                return False
            if not cfg.get('controlled_test'):
                if state == 'FL' and cfg.get('public_county') != 'ALL' and quote.get('jurisdiction') != cfg.get('public_county') + ', FL': return False
                if state == 'FL' and cfg.get('public_county') == 'ALL' and not quote.get('jurisdiction', '').endswith(', FL'): return False
                if state != 'FL' and (state not in PUBLIC_NO_SALES_TAX_STATES or quote.get('jurisdiction') != state): return False
        except sqlite3.Error:
            return False
    if state == 'FL':
        from datetime import datetime
        from zoneinfo import ZoneInfo
        return quote.get('version') == str(datetime.now(ZoneInfo('America/New_York')).year)
    return bool(quote)


def verify_payee(unit, cfg):
    if cfg and cfg.get('mode') == 'production':
        expected = cfg.get('merchant_id', '')
        actual = (unit.get('payee') or {}).get('merchant_id', '')
        if not re.fullmatch(r'[A-Za-z0-9]{1,40}', str(expected)) or not re.fullmatch(r'[A-Za-z0-9]{1,40}', str(actual)) or not secrets.compare_digest(str(expected), str(actual)):
            raise ValueError('PayPal merchant does not match configured merchant')


def approved_shipping(payload, order, cfg=None):
    """Verify the provider's approval and return its complete destination.

    This is a sandbox review snapshot, not an address validation or a tax quote.
    """
    units = payload.get('purchase_units') or []
    if (payload.get('id') != order['paypal_order_id'] or payload.get('status') != 'APPROVED'
            or len(units) != 1 or units[0].get('custom_id') != str(order['id'])):
        raise ValueError('PayPal approval does not match reservation')
    verify_payee(units[0], cfg)
    amount = units[0].get('amount') or {}
    shipping = units[0].get('shipping') or {}
    address = shipping.get('address') or {}
    name = (shipping.get('name') or {}).get('full_name')
    fields = ('address_line_1', 'admin_area_2', 'admin_area_1', 'postal_code', 'country_code')
    if (amount.get('currency_code') != 'USD' or amount.get('value') != money(order['total_cents'])
            or address.get('country_code') != order['country'] or not name
            or any(not isinstance(address.get(key), str) or not address[key].strip() for key in fields)):
        raise ValueError('PayPal amount or shipping details do not match')
    expected = order['address']
    pairs = [('address_line_1','line1'), ('address_line_2','line2'), ('admin_area_2','city'), ('admin_area_1','state'), ('postal_code','postal_code'), ('country_code','country')]
    if any(address.get(remote, '').strip().casefold() != expected.get(local, '').strip().casefold() for remote, local in pairs):
        raise ValueError('PayPal shipping address does not match the entered address')
    return {'name': name, 'address': {key: address.get(key, '') for key in
            ('address_line_1', 'address_line_2', 'admin_area_2', 'admin_area_1', 'postal_code', 'country_code')}}


@bp.after_request
def private_headers(response):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Robots-Tag'] = 'noindex, nofollow'
    return response


@bp.route('/books/diabetic-diets-2027/preorder/', methods=['GET','POST'])
def preorder():
    cfg=settings()
    configured = ready(cfg)
    browse_ready = (cfg['mode'] == 'sandbox' and os.path.isabs(cfg['database'])
                    and bool(cfg['window']) and cfg['us_shipping'] is not None
                    and current_app.secret_key and current_app.secret_key != 'dev-change-me')
    browse_ready = browse_ready or (cfg['mode'] == 'production' and configured)
    if not browse_ready or (request.method != 'GET' and not configured):
        return render_template('cookbook_preorder_unavailable.html'), 503
    cfg['checkout_configured'] = configured
    if request.method == 'GET':
        try:
            available=store.inventory(cfg['database'])
            shipping=store.shipping_settings(cfg['database'])
            cfg['us_shipping']=shipping['shipping_cents']
            cfg['free_shipping']=shipping['free_shipping_threshold_cents']
        except (sqlite3.Error, RuntimeError):
            current_app.logger.exception('Cookbook preorder inventory unavailable')
            return render_template('cookbook_preorder_unavailable.html'),503
        states = tuple((code,name) for code,name in US_STATES if code in PUBLIC_NO_SALES_TAX_STATES | {'FL'}) if cfg['mode'] == 'production' and not cfg.get('controlled_test') else US_STATES
        return render_template('cookbook_preorder.html', available=available, cfg=cfg, prices=store.prices(cfg['database']), money=money, csrf=csrf_token(), states=states)
    csrf_check()
    try:
        items={'paperback':int(request.form.get('paperback','0')), 'hardcover':int(request.form.get('hardcover','0'))}
        return submit_cart(cfg,{sku:q for sku,q in items.items() if q})
    except ValueError as exc:
        flash(str(exc),'error')
        return redirect(url_for('cookbook_preorders.preorder'))
    except (sqlite3.Error, RuntimeError):
        current_app.logger.exception('Could not reserve sandbox order')
        return render_template('cookbook_preorder_unavailable.html'),503


@bp.route('/shop/', methods=['GET','POST'])
def shop():
    cfg=settings()
    if cfg['mode'] == 'production': abort(404)
    if not ready(cfg): return render_template('cookbook_preorder_unavailable.html'),503
    try:
        products=store.product_catalog(cfg['database'])
        if request.method=='GET':
            return render_template('commerce_shop.html',products=products,money=money,csrf=csrf_token(),shipping=store.shipping_settings(cfg['database']),states=US_STATES)
        csrf_check()
        items={}
        for product in products:
            quantity=int(request.form.get('qty_'+product['sku'],'0'))
            if quantity: items[product['sku']]=quantity
        return submit_cart(cfg,items)
    except (ValueError,store.InventoryError) as exc:
        flash(str(exc),'error')
        return redirect(url_for('cookbook_preorders.shop'))
    except (sqlite3.Error,RuntimeError):
        current_app.logger.exception('Sandbox catalog unavailable')
        return render_template('cookbook_preorder_unavailable.html'),503


def submit_cart(cfg, items):
    if session.get('cookbook_order_id'):
        existing=owned_order(cfg)
        if existing['status'] == 'pending' and existing['paypal_order_id']:
            flash('Please cancel your earlier checkout before starting a new one.','info')
            return redirect(url_for('cookbook_preorders.cancelled'))
        if existing['status'] == 'pending' and existing['tax_quote']:
            return redirect(url_for('cookbook_preorders.quote_review'))
        if existing['status'] in ('pending','capture_in_progress','payment_uncertain'):
            return render_template('cookbook_preorder_review.html',order=existing),409
    country=request.form.get('country','')
    if country != 'US': raise ValueError('Orders currently ship to United States addresses only.')
    state = request.form.get('state', '').strip().upper()
    if state not in dict(US_STATES): raise ValueError('Choose a valid U.S. state.')
    if cfg['mode'] == 'production' and not cfg.get('controlled_test') and state not in PUBLIC_NO_SALES_TAX_STATES | {'FL'}:
        raise ValueError('Preorders currently ship to U.S. addresses; Florida delivery is limited to Miami-Dade County.')
    customer={'name':request.form.get('name',''), 'email':request.form.get('email',''), 'address':{'line1':request.form.get('line1',''), 'line2':request.form.get('line2',''), 'city':request.form.get('city',''), 'state':state, 'postal_code':request.form.get('postal_code',''), 'country':country}}
    if cfg['mode'] == 'production' and cfg.get('controlled_test') and items != {'paperback': 1}:
        raise ValueError('This verification checkout permits one paperback.')
    order=store.create_cart_reservation(cfg['database'],items,customer, controlled=cfg['mode'] == 'production' and cfg.get('controlled_test', False))
    try:
        if cfg['mode'] == 'production':
            with store.closing(store.connect(cfg['database'])) as db:
                review = db.execute('SELECT policy,evidence,reviewed_at FROM jurisdiction_reviews WHERE state=?', (state,)).fetchone()
            quote = production_tax.quote(order['address'], order['subtotal_cents'], order['shipping_cents'],
                review=dict(review) if review else None,
                reference_path=current_app.config.get('FLORIDA_ADDRESS_REFERENCE_DB_PATH',''),
                reference_path_2026=current_app.config.get('FLORIDA_ADDRESS_REFERENCE_2026_DB_PATH',''))
            if cfg.get('controlled_test'):
                county = current_app.config.get('COOKBOOK_CONTROLLED_FL_COUNTY', '').strip()
                if state != 'FL' or not county or quote.get('jurisdiction') != county + ', FL':
                    raise production_tax.TaxUnavailable('Verification destination is not approved')
            elif state == 'FL' and not (cfg.get('public_county') == 'ALL' and quote.get('jurisdiction','').endswith(', FL')) and (cfg.get('public_county') != 'Miami-Dade' or quote.get('jurisdiction') != cfg['public_county'] + ', FL'):
                raise production_tax.TaxUnavailable('Public preorder destination is not approved')
            elif state != 'FL' and (state not in PUBLIC_NO_SALES_TAX_STATES or quote.get('jurisdiction') != state):
                raise production_tax.TaxUnavailable('Public preorder destination is not approved')
        else:
            quote = sandbox_tax.quote(order['address'], order['subtotal_cents'], order['shipping_cents'], reference_path=current_app.config.get('FLORIDA_ADDRESS_REFERENCE_DB_PATH',''), reference_path_2026=current_app.config.get('FLORIDA_ADDRESS_REFERENCE_2026_DB_PATH',''), preorder_rate_year=2027)
        store.save_tax_quote(cfg['database'], order['id'], quote)
    except (sandbox_tax.TaxUnavailable, production_tax.TaxUnavailable, ValueError, sqlite3.Error):
        store.cancel_unissued(cfg['database'],order['id'])
        if cfg['mode'] == 'production':
            flash('We could not confirm an eligible delivery address and tax. Please check your address or contact us for help.', 'error')
        elif state == 'FL':
            flash('We could not calculate a reliable sandbox tax quote for this address. Enter the complete street address, including its direction and street type (such as Court or Avenue), and check the city and ZIP. Contact us if it still does not match.', 'error')
        else:
            flash('We could not calculate a reliable sandbox tax quote for this address. Please check the address or contact us for help.', 'error')
        return redirect(url_for('cookbook_preorders.preorder' if request.endpoint == 'cookbook_preorders.preorder' else 'cookbook_preorders.shop'))
    session['cookbook_order_id'] = order['id']
    return redirect(url_for('cookbook_preorders.quote_review'), 303)


@bp.route('/books/diabetic-diets-2027/preorder/quote/', methods=['GET','POST'])
def quote_review():
    cfg=settings()
    if not ready(cfg): abort(503)
    order=owned_order(cfg)
    if order['status'] != 'pending' or order['total_cents'] is None or not current_tax_quote(order):
        return render_template('cookbook_preorder_review.html',order=order),409
    if order['paypal_order_id']:
        return redirect(url_for('cookbook_preorders.cancelled'))
    if request.method == 'GET':
        return render_template('cookbook_preorder_quote.html',order=order,money=money,csrf=csrf_token())
    csrf_check()
    try:
        result=paypal(cfg,'POST','/v2/checkout/orders',body=paypal_body(order,cfg),request_id=order['id'].replace('-', '')+'-c')
        target=approval_link(result,cfg)
        paypal_id=result.get('id','')
        if not paypal_id or len(paypal_id)>100:
            raise ValueError('Invalid PayPal order ID')
        store.set_checkout(cfg['database'],order['id'],paypal_id)
    except (requests.RequestException, KeyError, ValueError, RuntimeError, sqlite3.Error):
        current_app.logger.exception('Could not create sandbox PayPal order')
        store.cancel_unissued(cfg['database'],order['id'])
        flash('PayPal checkout could not be started. Please try again.','error')
        return redirect(url_for('cookbook_preorders.preorder'))
    return redirect(target,303)


@bp.get('/books/diabetic-diets-2027/preorder/approved/')
def approved():
    cfg=settings()
    if not ready(cfg): abort(503)
    order=owned_order(cfg)
    if request.args.get('token') != order['paypal_order_id']:
        abort(400)
    if order['status'] in ('paid','shipped'):
        return redirect(url_for('cookbook_preorders.complete'))
    if order['status'] != 'pending' or not current_tax_quote(order) or order['total_cents'] is None:
        return render_template('cookbook_preorder_review.html',order=order),409
    try:
        remote = paypal(cfg, 'GET', '/v2/checkout/orders/' + order['paypal_order_id'])
        shipping = approved_shipping(remote, order, cfg)
        store.save_review(cfg['database'], order['id'], shipping)
    except ValueError as exc:
        current_app.logger.warning('Sandbox preorder review could not be verified')
        mismatch = str(exc) == 'PayPal shipping address does not match the entered address'
        return render_template('cookbook_preorder_review.html', order=order, address_mismatch=mismatch), 409
    except (requests.RequestException, KeyError, sqlite3.Error):
        current_app.logger.warning('Sandbox preorder review could not be verified')
        return render_template('cookbook_preorder_review.html', order=order), 409
    return render_template('cookbook_preorder_confirm.html',order=order,shipping=shipping,csrf=csrf_token(),money=money)


def verified_capture(payload, order, cfg=None, *, allow_partial_refunded=False):
    if payload.get('id') != order['paypal_order_id'] or payload.get('status') != 'COMPLETED':
        raise ValueError('PayPal order is not complete')
    units=payload.get('purchase_units') or []
    if len(units)!=1 or units[0].get('custom_id') != str(order['id']):
        raise ValueError('PayPal order does not match reservation')
    verify_payee(units[0], cfg)
    ship=units[0].get('shipping') or {}
    address=ship.get('address') or {}
    if (address.get('country_code') != order['country']
            or not all(address.get(key) for key in ('address_line_1','admin_area_2','postal_code'))
            or not (ship.get('name') or {}).get('full_name')):
        raise ValueError('Shipping details are incomplete or country changed')
    if order.get('approved_shipping'):
        destination = {'name': (ship.get('name') or {}).get('full_name'),
                       'address': {key: address.get(key, '') for key in
                                   ('address_line_1', 'address_line_2', 'admin_area_2', 'admin_area_1', 'postal_code', 'country_code')}}
        if destination != order['approved_shipping']:
            raise ValueError('Captured shipping destination differs from the reviewed destination')
    captures=units[0].get('payments',{}).get('captures',[])
    if len(captures)!=1:
        raise ValueError('Expected one capture')
    capture=captures[0]; amount=capture.get('amount') or {}
    allowed_statuses = ('COMPLETED','PARTIALLY_REFUNDED') if allow_partial_refunded else ('COMPLETED',)
    if capture.get('status') not in allowed_statuses or amount.get('currency_code') != 'USD' or amount.get('value') != money(order['total_cents']) or not capture.get('id'):
        raise ValueError('PayPal capture does not match reservation')
    payer=payload.get('payer') or (payload.get('payment_source') or {}).get('paypal') or {}
    return capture['id'], {'name':(ship.get('name') or {}).get('full_name',''),
                           'address':address,'email':payer.get('email_address','')}


@bp.post('/books/diabetic-diets-2027/preorder/capture/')
def capture():
    csrf_check()
    cfg=settings()
    if not ready(cfg): abort(503)
    owned=owned_order(cfg)
    if owned['status'] in ('paid','shipped'):
        return redirect(url_for('cookbook_preorders.complete'))
    if not current_tax_quote(owned) or owned['total_cents'] is None or not owned['paypal_order_id']:
        return render_template('cookbook_preorder_review.html', order=owned), 409
    try:
        remote = paypal(cfg, 'GET', '/v2/checkout/orders/' + owned['paypal_order_id'])
        shipping = approved_shipping(remote, owned, cfg)
        if not owned['approved_shipping'] or shipping != owned['approved_shipping']:
            raise ValueError('Destination was not reviewed or has changed')
        # Commit before the external call; a crash leaves a non-expiring hold.
        store.begin_capture(cfg['database'], owned['id'], shipping)
    except (requests.RequestException, KeyError, ValueError, sqlite3.Error):
        return render_template('cookbook_preorder_review.html', order=owned), 409
    try:
        captured = paypal(cfg, 'POST', '/v2/checkout/orders/' + owned['paypal_order_id'] + '/capture', body={}, request_id=owned['id'].replace('-', '') + '-p')
        capture_id, buyer = verified_capture(captured, owned, cfg)
        store.mark_paid(cfg['database'], owned['id'], capture_id, buyer)
    except (requests.RequestException, KeyError, ValueError, sqlite3.Error):
        store.mark_uncertain(cfg['database'], owned['id'])
        current_app.logger.warning('Sandbox capture requires reconciliation')
        return render_template('cookbook_preorder_review.html', order=owned), 409
    return redirect(url_for('cookbook_preorders.complete'))


@bp.get('/books/diabetic-diets-2027/preorder/complete/')
def complete():
    cfg=settings()
    if not provider_ready(cfg): abort(503)
    order=owned_order(cfg)
    if order['status'] not in ('paid','shipped'):
        return render_template('cookbook_preorder_review.html',order=order),409
    return render_template('cookbook_preorder_complete.html',order=order,money=money)


@bp.route('/books/diabetic-diets-2027/preorder/cancelled/', methods=['GET','POST'])
def cancelled():
    cfg=settings()
    if not provider_ready(cfg): abort(503)
    order=owned_order(cfg)
    if order['status'] in ('paid','shipped'):
        return redirect(url_for('cookbook_preorders.complete'))
    if order['status'] == 'cancelled':
        session.pop('cookbook_order_id', None)
        flash('This reservation has already expired or been cancelled. No payment was taken through this checkout.', 'info')
        return redirect(url_for('cookbook_preorders.preorder'))
    if request.method == 'GET':
        return render_template('cookbook_preorder_cancel.html',order=order,csrf=csrf_token())
    csrf_check()
    try:
        if order['status'] != 'pending' or not order['paypal_order_id']:
            raise ValueError('Order cannot be cancelled')
        remote = paypal(cfg, 'GET', '/v2/checkout/orders/' + order['paypal_order_id'])
        if remote.get('id') != order['paypal_order_id'] or remote.get('status') not in ('CREATED','PAYER_ACTION_REQUIRED','APPROVED'):
            raise ValueError('Payment status needs review')
        store.cancel_pending(cfg['database'], order['id'])
    except (requests.RequestException, ValueError, KeyError, sqlite3.Error):
        return render_template('cookbook_preorder_review.html', order=order), 409
    session.pop('cookbook_order_id',None)
    flash('Your checkout was cancelled. No payment was taken through this checkout.','info')
    return redirect(url_for('cookbook_preorders.preorder'))


def reconcile_paid_order(cfg, order_id):
    """Check PayPal without initiating a new payment or freeing inventory."""
    if not provider_ready(cfg):
        raise ValueError('Payment provider is not configured')
    order = store.get_order(cfg['database'], order_id)
    if not order or order['status'] not in ('capture_in_progress','payment_uncertain') or not order['paypal_order_id']:
        raise ValueError('Order cannot be reconciled')
    result = paypal(cfg, 'GET', '/v2/checkout/orders/' + order['paypal_order_id'])
    capture_id, buyer = verified_capture(result, order, cfg)
    store.mark_paid(cfg['database'], order_id, capture_id, buyer)


@bp.post('/paypal/cookbooks/webhook/')
def webhook():
    cfg=settings()
    if not provider_ready(cfg): abort(503)
    event=request.get_json(silent=True)
    if not isinstance(event,dict): abort(400)
    verification={
        'auth_algo':request.headers.get('PAYPAL-AUTH-ALGO',''),
        'cert_url':request.headers.get('PAYPAL-CERT-URL',''),
        'transmission_id':request.headers.get('PAYPAL-TRANSMISSION-ID',''),
        'transmission_sig':request.headers.get('PAYPAL-TRANSMISSION-SIG',''),
        'transmission_time':request.headers.get('PAYPAL-TRANSMISSION-TIME',''),
        'webhook_id':cfg['webhook_id'], 'webhook_event':event,
    }
    try:
        result=paypal(cfg,'POST','/v1/notifications/verify-webhook-signature',body=verification)
    except (requests.RequestException,KeyError,ValueError):
        current_app.logger.warning('Webhook verification unavailable')
        return '',503
    if result.get('verification_status')!='SUCCESS':
        return '',400
    if event.get('event_type') == 'PAYMENT.CAPTURE.REVERSED':
        # A reversal needs operator reconciliation; acknowledging it as an
        # ignored event would hide a financial change from administration.
        current_app.logger.error('Verified capture reversal requires manual reconciliation')
        return '',503
    if event.get('event_type') == 'PAYMENT.CAPTURE.REFUNDED':
        resource = event.get('resource') or {}
        amount = resource.get('amount') or {}
        refund_id = resource.get('id', '')
        links = [link.get('href', '') for link in resource.get('links', []) if link.get('rel') == 'up']
        if (resource.get('status') != 'COMPLETED' or not re.fullmatch(r'[A-Za-z0-9]{1,100}', refund_id)
                or amount.get('currency_code') != 'USD' or not re.fullmatch(r'\d{1,8}\.\d{2}', amount.get('value', '')) or len(links) != 1):
            return '', 503
        parsed = urlparse(links[0])
        match = re.fullmatch(r'/v2/payments/captures/([A-Za-z0-9]{1,100})', parsed.path)
        allowed_hosts = ('api-m.sandbox.paypal.com', 'api.sandbox.paypal.com') if cfg['mode'] == 'sandbox' else ('api-m.paypal.com', 'api.paypal.com')
        if parsed.scheme != 'https' or parsed.hostname not in allowed_hosts or parsed.username or parsed.password or parsed.port not in (None,443) or not match:
            return '', 503
        dollars, cents = amount['value'].split('.')
        try:
            refund_amount = int(dollars)*100+int(cents)
            if store.known_partial_refund(cfg['database'], match.group(1), refund_id, refund_amount):
                current_app.logger.warning('Verified partial refund webhook acknowledged')
            else:
                store.record_verified_full_refund(cfg['database'], match.group(1), refund_id, refund_amount)
                current_app.logger.warning('Verified full refund webhook acknowledged')
        except (ValueError, sqlite3.Error):
            current_app.logger.warning('Refund needs manual reconciliation')
            return '', 503
        return '', 204
    if event.get('event_type') != 'PAYMENT.CAPTURE.COMPLETED':
        return '',204
    resource=event.get('resource') or {}
    provider_id=((resource.get('supplementary_data') or {}).get('related_ids') or {}).get('order_id','')
    if not provider_id:
        return '',400
    try:
        row=store.by_paypal(cfg['database'],provider_id)
        if not row:
            return '',204
        if row['status'] in ('paid','shipped','refunded'):
            if row['capture_id'] == resource.get('id'):
                current_app.logger.warning('Verified duplicate capture webhook acknowledged')
                return '',204
            current_app.logger.warning('Verified capture webhook conflicts with recorded capture')
            return '',409
        reconcile_paid_order(cfg,row['id'])
    except (requests.RequestException,KeyError,ValueError,sqlite3.Error):
        current_app.logger.warning('Webhook reconciliation needs retry')
        return '',503
    return '',204


def issue_partial_refund(cfg, order_id, request_key, merchandise_cents, shipping_cents, tax_cents):
    if not provider_ready(cfg): raise ValueError('Payment provider is not configured')
    previous = store.partial_refund_by_request(cfg['database'], request_key)
    if previous:
        if previous['order_id'] != str(order_id) or tuple(previous[k] for k in ('merchandise_cents','shipping_cents','tax_cents')) != (merchandise_cents,shipping_cents,tax_cents):
            raise ValueError('Refund key already used for another request')
        return previous
    order=store.get_order(cfg['database'], order_id)
    if not order or not order.get('paypal_order_id'): raise ValueError('Order is unavailable')
    remote=paypal(cfg, 'GET', '/v2/checkout/orders/' + order['paypal_order_id'])
    capture_id,_=verified_capture(remote,order,cfg,allow_partial_refunded=True)
    if capture_id != order.get('capture_id'): raise ValueError('Capture does not match')
    refund, created = store.begin_partial_refund(cfg['database'], order_id, request_key, merchandise_cents, shipping_cents, tax_cents)
    if not created:
        return refund
    try:
        result = paypal(cfg, 'POST', '/v2/payments/captures/' + capture_id + '/refund',
                        body={'amount':{'currency_code':'USD','value':money(refund['amount_cents'])}, 'custom_id':refund['id']},
                        request_id='partial-' + refund['id'])
        amount = result.get('amount') or {}
        if result.get('status') != 'COMPLETED' or not result.get('id') or result.get('custom_id') != refund['id'] or amount.get('currency_code') != 'USD' or amount.get('value') != money(refund['amount_cents']):
            raise ValueError('Refund requires reconciliation')
        store.finish_partial_refund(cfg['database'],refund['id'],result['id'])
    except (requests.RequestException, KeyError, ValueError, sqlite3.Error):
        store.uncertain_partial_refund(cfg['database'],refund['id'])
        raise ValueError('Refund requires reconciliation')
    return store.partial_refund(cfg['database'],refund['id'])


def reconcile_partial_refund(cfg, refund_id, provider_id):
    if not provider_ready(cfg) or not re.fullmatch(r'[A-Za-z0-9]{1,100}',provider_id or ''):
        raise ValueError('Refund information is invalid')
    refund=store.partial_refund(cfg['database'],refund_id)
    if not refund or refund['status'] not in ('in_progress','uncertain','completed'):
        raise ValueError('Refund is unavailable')
    result=paypal(cfg,'GET','/v2/payments/refunds/'+provider_id)
    amount=result.get('amount') or {}
    links=[x.get('href','') for x in result.get('links',[]) if x.get('rel')=='up']
    allowed=('api-m.sandbox.paypal.com','api.sandbox.paypal.com') if cfg['mode']=='sandbox' else ('api-m.paypal.com','api.paypal.com')
    parsed=urlparse(links[0]) if len(links)==1 else None
    if (result.get('id')!=provider_id or result.get('status')!='COMPLETED' or result.get('custom_id')!=refund['id'] or
        amount.get('currency_code')!='USD' or amount.get('value')!=money(refund['amount_cents']) or
        not parsed or parsed.scheme!='https' or parsed.hostname not in allowed or
        parsed.path!='/v2/payments/captures/'+refund['capture_id']):
        raise ValueError('Provider refund does not match the recorded request')
    store.finish_partial_refund(cfg['database'],refund_id,provider_id)


def reconcile_full_refund(cfg, order_id):
    with store.closing(store.connect(cfg['database'])) as db:
        row = db.execute("SELECT r.status,r.amount_cents,r.provider_refund_id,p.capture_id FROM refunds r JOIN payments p ON p.order_id=r.order_id WHERE r.order_id=?", (order_id,)).fetchone()
    if not row or row['status'] not in ('pending', 'uncertain') or not re.fullmatch(r'[A-Za-z0-9]{1,100}', row['provider_refund_id'] or ''):
        raise ValueError('Refund requires manual review')
    result = paypal(cfg, 'GET', '/v2/payments/refunds/' + row['provider_refund_id'])
    amount = result.get('amount') or {}
    links = [x.get('href', '') for x in result.get('links', []) if x.get('rel') == 'up']
    allowed = ('api-m.sandbox.paypal.com', 'api.sandbox.paypal.com') if cfg['mode'] == 'sandbox' else ('api-m.paypal.com', 'api.paypal.com')
    parsed = urlparse(links[0]) if len(links) == 1 else None
    if (result.get('id') != row['provider_refund_id'] or amount.get('currency_code') != 'USD' or amount.get('value') != money(row['amount_cents']) or
            not parsed or parsed.scheme != 'https' or parsed.hostname not in allowed or parsed.username or parsed.password or parsed.port not in (None,443) or
            parsed.path != '/v2/payments/captures/' + row['capture_id']):
        raise ValueError('PayPal refund does not match the recorded payment')
    if result.get('status') == 'PENDING':
        store.pending_refund(cfg['database'], order_id, row['provider_refund_id'])
        return 'pending'
    if result.get('status') == 'COMPLETED':
        store.record_verified_full_refund(cfg['database'], row['capture_id'], row['provider_refund_id'], row['amount_cents'])
        return 'completed'
    raise ValueError('PayPal refund needs review')


def release_pending_order(cfg, order_id):
    """Release only after checking PayPal; never release an uncertain capture."""
    if not provider_ready(cfg):
        raise ValueError('Payment provider is not configured')
    order = store.get_order(cfg['database'], order_id)
    if not order or order['status'] != 'pending':
        raise ValueError('This reservation cannot be released')
    if order['paypal_order_id']:
        remote = paypal(cfg, 'GET', '/v2/checkout/orders/' + order['paypal_order_id'])
        if remote.get('id') != order['paypal_order_id'] or remote.get('status') not in ('CREATED','PAYER_ACTION_REQUIRED','APPROVED'):
            raise ValueError('Provider state requires reconciliation')
    store.cancel_pending(cfg['database'], order_id)


def admin_access(view):
    @functools.wraps(view)
    def wrapped(*args,**kwargs):
        if not session.get('admin_logged_in'):
            return redirect(url_for('admin_login'))
        # Never expose fulfillment information under development defaults.
        password=os.getenv('ADMIN_PASSWORD','')
        if not password or password=='change-this-password' or not current_app.secret_key or current_app.secret_key=='dev-change-me':
            abort(503)
        return view(*args,**kwargs)
    return wrapped


def run_admin_action(cfg, form):
    try:
        if form.get('action')=='limits':
            store.set_limits(cfg['database'],int(form['paperback_limit']),int(form['hardcover_limit']),int(form['paperback_on_hand']),int(form['hardcover_on_hand']))
            flash('Preorder limits updated.','success')
        elif form.get('action')=='release':
            release_pending_order(cfg,form['order_id'])
            flash('Unpaid reservation released.','success')
        elif form.get('action')=='reconcile':
            reconcile_paid_order(cfg,form['order_id'])
            flash('Payment verified and order marked paid.','success')
        elif form.get('action')=='refund':
            order_id = form['order_id']
            if cfg['mode'] == 'production':
                if not provider_ready(cfg): raise ValueError('Payment provider unavailable')
                original = store.get_order(cfg['database'], order_id)
                if not original or not original.get('paypal_order_id'): raise ValueError('Order unavailable')
                remote = paypal(cfg, 'GET', '/v2/checkout/orders/' + original['paypal_order_id'])
                verified_id, _ = verified_capture(remote, original, cfg)
                if verified_id != original.get('capture_id'): raise ValueError('Capture does not match')
            refund = store.begin_refund(cfg['database'], order_id)
            try:
                result = paypal(cfg, 'POST', '/v2/payments/captures/' + refund['capture_id'] + '/refund', body={'amount': {'currency_code':'USD','value':money(refund['total_cents'])}}, request_id=order_id.replace('-', '') + '-r')
                amount = result.get('amount') or {}
                if result.get('status') not in ('PENDING','COMPLETED') or not re.fullmatch(r'[A-Za-z0-9]{1,100}',result.get('id','')) or amount.get('currency_code') != 'USD' or amount.get('value') != money(refund['total_cents']):
                    raise ValueError('Refund requires reconciliation')
                if result['status'] == 'PENDING':
                    store.pending_refund(cfg['database'], order_id, result['id'])
                else:
                    store.finish_refund(cfg['database'], order_id, result['id'])
            except (requests.RequestException, KeyError, ValueError, sqlite3.Error):
                store.uncertain_refund(cfg['database'], order_id)
                raise ValueError('Refund requires reconciliation')
            flash('Refund pending with PayPal.' if result['status'] == 'PENDING' else 'Refund recorded. Inventory remains allocated for review.', 'success')
        elif form.get('action')=='check_refund':
            status = reconcile_full_refund(cfg, form['order_id'])
            flash('Refund is still pending with PayPal.' if status == 'pending' else 'PayPal confirmed the refund.', 'success')
        elif form.get('action')=='state_pause':
            from deploy.randy_commerce.nexus_monitor import TABLE, EXEMPT
            state = form.get('state','')
            value = form.get('paused','')
            if state not in TABLE['state_thresholds'] or state == 'FL' or state in EXEMPT or value not in ('0','1'):
                raise ValueError('State pause unavailable')
            with store.closing(store.connect(cfg['database'])) as db:
                db.execute('BEGIN IMMEDIATE')
                db.execute('CREATE TABLE IF NOT EXISTS nexus_pause_history (id INTEGER PRIMARY KEY, state TEXT NOT NULL, paused INTEGER NOT NULL, created_at TEXT NOT NULL)')
                db.execute('INSERT INTO commerce_settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', ('nexus_pause:'+state,int(value)))
                db.execute("INSERT INTO nexus_pause_history(state,paused,created_at) VALUES (?,?,datetime('now'))", (state,int(value)))
                db.commit()
            flash(('Paused ' if value == '1' else 'Resumed ') + state + ' checkout.', 'success')
        elif form.get('action')=='partial_refund':
            result = issue_partial_refund(cfg,form['order_id'],form.get('request_key',''),
                int(form.get('merchandise_cents','0')),int(form.get('shipping_cents','0')),int(form.get('tax_cents','0')))
            flash('Refund confirmed.' if result['status']=='completed' else 'Refund requires provider reconciliation before any retry.', 'success' if result['status']=='completed' else 'error')
        elif form.get('action')=='reconcile_partial_refund':
            reconcile_partial_refund(cfg,form['refund_id'],form.get('provider_refund_id','').strip())
            flash('Refund verified and recorded.', 'success')
        elif form.get('action')=='shipping_delay':
            store.queue_shipping_delay(cfg['database'], form['order_id'], form.get('message', ''), form.get('revised_date', ''), form.get('response_due', ''))
            flash('Shipping update queued.', 'success')
        elif form.get('action')=='delay_response':
            store.record_delay_response(cfg['database'], form['delay_id'], form.get('response', ''), form.get('evidence', ''))
            flash('Customer response recorded. Cancellation requests require a refund.', 'success')
        elif form.get('action')=='retry_notification':
            with store.closing(store.connect(cfg['database'])) as db:
                columns = {row['name'] for row in db.execute('PRAGMA table_info(notifications)')}
                reset = ",next_attempt_at=NULL" if 'next_attempt_at' in columns else ''
                changed = db.execute("UPDATE notifications SET status='pending'" + reset + " WHERE id=? AND status IN ('retry','uncertain')", (int(form['notification_id']),)).rowcount
                if not changed: raise ValueError('Notification cannot be retried')
            flash('Notification queued for retry.','success')
        elif form.get('action')=='ship':
            store.mark_shipped(cfg['database'],form['order_id'],form.get('tracking',''),form.get('carrier',''))
            flash('Order marked shipped; confirmation queued.','success')
        else: abort(400)
    except (ValueError, KeyError, requests.RequestException, store.InventoryError, sqlite3.Error):
        flash('The action could not be confirmed. Check the order and PayPal before retrying a refund.', 'error')


@bp.route('/internal/commerce/orders/', methods=['GET', 'POST'])
def internal_orders():
    """Dedicated server-to-server interface; never accepts browser sessions."""
    expected = os.environ.get('COMMERCE_BRIDGE_TOKEN', '')
    supplied = request.headers.get('Authorization', '')
    if not re.fullmatch(r'[a-f0-9]{64}', expected) or not secrets.compare_digest(supplied, 'Bearer ' + expected):
        abort(404)
    cfg = settings()
    if cfg['mode'] != 'production' or not provider_ready(cfg):
        abort(503)
    if request.method == 'GET':
        try:
            from deploy.randy_commerce.nexus_monitor import snapshot
            orders = store.orders(cfg['database'])
            with store.closing(store.connect(cfg['database'])) as db:
                refunds = {row['order_id']: dict(row) for row in db.execute('SELECT order_id,status,provider_refund_id FROM refunds')}
            for order in orders:
                order['created_at'] = order['created_at'].isoformat()
                order['refund'] = refunds.get(order['id'])
            response = jsonify(orders=orders, inventory=store.inventory(cfg['database']), nexus=snapshot(cfg['database']))
        except (sqlite3.Error, RuntimeError):
            abort(503)
    else:
        if not request.is_json or (request.content_length or 0) > 8192:
            abort(400)
        form = request.get_json(silent=True)
        if not isinstance(form, dict) or form.get('action') not in ('ship', 'refund', 'partial_refund', 'reconcile', 'check_refund', 'state_pause'):
            abort(400)
        if form['action'] != 'state_pause' and not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', str(form.get('order_id', ''))):
            abort(400)
        if any(not isinstance(value, str) or len(value) > 200 for value in form.values()):
            abort(400)
        if form['action'] == 'partial_refund' and not re.fullmatch(r'[a-f0-9]{32}', form.get('request_key', '')):
            abort(400)
        run_admin_action(cfg, form)
        messages = get_flashed_messages(with_categories=True)
        response = jsonify(messages=messages)
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.post('/internal/commerce/login-attempt/')
def internal_login_attempt():
    expected = os.environ.get('COMMERCE_BRIDGE_TOKEN', '')
    if not re.fullmatch(r'[a-f0-9]{64}', expected) or not secrets.compare_digest(request.headers.get('Authorization', ''), 'Bearer ' + expected):
        abort(404)
    cfg = settings()
    if cfg['mode'] != 'production' or not os.path.isfile(cfg['database']):
        abort(503)
    try:
        import time
        with store.closing(store.connect(cfg['database'])) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM admin_login_attempts WHERE attempted_at < ?', (int(time.time()) - 300,))
            count = db.execute('SELECT count(*) FROM admin_login_attempts').fetchone()[0]
            if count >= 10:
                db.commit()
                return Response(status=429, headers={'Cache-Control': 'no-store'})
            db.execute('INSERT INTO admin_login_attempts(attempted_at) VALUES (?)', (int(time.time()),))
            db.commit()
    except sqlite3.Error:
        abort(503)
    return Response(status=204, headers={'Cache-Control': 'no-store'})


@bp.post('/internal/commerce/login-code/')
def internal_login_code():
    expected = os.environ.get('COMMERCE_BRIDGE_TOKEN', '')
    if not re.fullmatch(r'[a-f0-9]{64}', expected) or not secrets.compare_digest(request.headers.get('Authorization', ''), 'Bearer ' + expected):
        abort(404)
    cfg = settings()
    body = request.get_json(silent=True)
    if cfg['mode'] != 'production' or not os.path.isfile(cfg['database']):
        abort(503)
    if not isinstance(body, dict) or body.get('action') not in ('create', 'verify') or not re.fullmatch(r'[a-f0-9]{64}', str(body.get('id', ''))) or not re.fullmatch(r'[a-f0-9]{64}', str(body.get('digest', ''))):
        abort(400)
    try:
        import time
        now = int(time.time())
        with store.closing(store.connect(cfg['database'])) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS admin_login_codes (id TEXT PRIMARY KEY, digest TEXT NOT NULL, expires_at INTEGER NOT NULL)')
            db.execute('DELETE FROM admin_login_codes WHERE expires_at <= ?', (now,))
            if body['action'] == 'create':
                db.execute('INSERT INTO admin_login_codes VALUES (?, ?, ?)', (body['id'], body['digest'], now + 300))
                db.commit()
                return Response(status=204, headers={'Cache-Control': 'no-store'})
            row = db.execute('SELECT digest FROM admin_login_codes WHERE id=?', (body['id'],)).fetchone()
            valid = bool(row and secrets.compare_digest(row['digest'], body['digest']))
            if valid:
                db.execute('DELETE FROM admin_login_codes WHERE id=?', (body['id'],))
            db.commit()
            return Response(status=204 if valid else 401, headers={'Cache-Control': 'no-store'})
    except sqlite3.Error:
        abort(503)


@bp.route('/admin/cookbook-preorders/', methods=['GET','POST'])
@admin_access
def admin():
    cfg=settings()
    if not cfg['database']:
        return render_template('cookbook_preorder_unavailable.html'),503
    if request.method=='POST':
        # Reuse the established admin CSRF protection.
        expected=session.get('admin_csrf_token',''); submitted=request.form.get('csrf_token','')
        if not expected or not secrets.compare_digest(expected,submitted): abort(400)
        run_admin_action(cfg, request.form)
        return redirect(url_for('cookbook_preorders.admin'))
    try:
        with store.closing(store.connect(cfg['database'])) as db:
            notifications = [dict(row) for row in db.execute("SELECT * FROM notifications WHERE status != 'sent' ORDER BY id DESC LIMIT 500")]
        order_list = store.orders(cfg['database'])
        return render_template('admin/cookbook_preorders.html',inventory=store.inventory(cfg['database']),orders=order_list,notifications=notifications,delays=store.shipping_delay_history(cfg['database']),partial_refunds=store.partial_refund_history(cfg['database']),refund_keys={o['id']:secrets.token_hex(16) for o in order_list},money=money)
    except (sqlite3.Error,RuntimeError):
        current_app.logger.exception('Cookbook preorder admin unavailable')
        return render_template('cookbook_preorder_unavailable.html'),503


@bp.route('/admin/commerce/products/', methods=['GET','POST'])
@admin_access
def manage_products():
    cfg=settings()
    if not cfg['database']: abort(503)
    if request.method=='POST':
        expected=session.get('admin_csrf_token',''); submitted=request.form.get('csrf_token','')
        if not expected or not secrets.compare_digest(expected,submitted): abort(400)
        try:
            store.save_product(cfg['database'],product_id=request.form.get('product_id','').strip(),
                product_name=request.form.get('product_name',''),sku=request.form.get('sku','').strip(),
                variant_name=request.form.get('variant_name',''),price_cents=int(request.form.get('price_cents','')),
                capacity=int(request.form.get('capacity','')),purchase_type=request.form.get('purchase_type',''),
                commitment=request.form.get('commitment',''),on_hand=int(request.form.get('on_hand','')),
                description=request.form.get('description',''),image_path=request.form.get('image_path',''),
                isbn=request.form.get('isbn',''),active=request.form.get('active')=='1')
            flash('Product saved. Existing order snapshots and allocations remain in place.','success')
        except (ValueError,store.InventoryError,sqlite3.Error) as exc:
            current_app.logger.warning('Catalog update rejected: %s',type(exc).__name__)
            flash('Product could not be saved. Check the fields and existing commitments.','error')
        return redirect(url_for('cookbook_preorders.manage_products'))
    return render_template('admin/commerce_products.html',products=store.product_catalog(cfg['database'],include_inactive=True),money=money)


@bp.get('/admin/commerce/orders.csv')
@admin_access
def export_orders():
    cfg=settings()
    if not cfg['database']: abort(503)
    filters={key:request.args.get(key,'').strip() for key in ('start','end','status','sku','jurisdiction')}
    # Validate filters before sending response headers.
    try:
        rows=store.report_rows(cfg['database'],**filters)
        first=next(rows,None)
    except (ValueError,sqlite3.Error):
        abort(400)
    def safe(value):
        value=str(value or '')
        return "'"+value if value.lstrip().startswith(('=','+','-','@')) else value
    def output():
        buffer=io.StringIO(newline=''); writer=csv.writer(buffer)
        writer.writerow(['order_id','created_at','status','merchandise_cents','shipping_cents','tax_cents','total_cents','jurisdiction','capture_id'])
        yield buffer.getvalue(); buffer.seek(0); buffer.truncate(0)
        from itertools import chain
        for order in chain([first] if first else [],rows):
            quote=json.loads(order['quote_json']) if order['quote_json'] else {}
            writer.writerow([safe(order['id']),order['created_at'],safe(order['display_status']),order['subtotal_cents'],order['shipping_cents'],order['tax_cents'],order['total_cents'],safe(quote.get('jurisdiction','')),safe(order['capture_id'])])
            yield buffer.getvalue(); buffer.seek(0); buffer.truncate(0)
    return Response(stream_with_context(output()),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename="sandbox-orders.csv"'})


@bp.get('/admin/commerce/fulfillment.csv')
@admin_access
def export_fulfillment():
    cfg = settings()
    if not cfg['database']: abort(503)
    def safe(value):
        value = str(value or '')
        return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value
    with store.closing(store.connect(cfg['database'])) as db:
        ids = [row['id'] for row in db.execute("SELECT id FROM orders WHERE status='paid' ORDER BY created_at,id")]
    output = io.StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['order_id', 'status', 'name', 'address_line_1', 'address_line_2', 'city', 'state', 'postal_code', 'country', 'email', 'sku', 'product', 'edition', 'quantity', 'shipping_window', 'shipped_at', 'carrier', 'tracking_number'])
    for order_id in ids:
        order = store.get_order(cfg['database'], order_id)
        approved = order.get('approved_shipping') or {}
        address = approved.get('address') or {}
        fallback = order['address']
        fields = [order_id, order['status'], approved.get('name') or order['name'],
                  address.get('address_line_1') or fallback.get('line1'),
                  address.get('address_line_2') or fallback.get('line2'),
                  address.get('admin_area_2') or fallback.get('city'),
                  address.get('admin_area_1') or fallback.get('state'),
                  address.get('postal_code') or fallback.get('postal_code'),
                  address.get('country_code') or fallback.get('country'), order['email']]
        for item in order['items']:
            writer.writerow([safe(v) for v in fields + [item['sku'], item['product_name'], item['variant_name'], item['quantity'], item['fulfillment_commitment'], order.get('shipped_at'), order.get('carrier'), order.get('tracking_number')]])
    return Response(output.getvalue(), mimetype='text/csv', headers={'Content-Disposition':'attachment; filename="fulfillment.csv"', 'Cache-Control':'no-store'})


@bp.route('/admin/commerce/state-sales/', methods=['GET','POST'])
@admin_access
def state_sales():
    cfg = settings()
    if not cfg['database']: abort(503)
    if request.method == 'POST':
        expected=session.get('admin_csrf_token',''); submitted=request.form.get('csrf_token','')
        if not expected or not secrets.compare_digest(expected,submitted): abort(400)
        try:
            if request.form.get('action') == 'review':
                store.record_jurisdiction_review(cfg['database'], request.form.get('state',''), request.form.get('policy',''), request.form.get('evidence',''))
                flash('Jurisdiction review recorded. Production checkout remains disabled until release.', 'success')
                return redirect(url_for('cookbook_preorders.state_sales'))
            source = request.form.get('source','')
            store.record_external_sale(cfg['database'], source, request.form.get('reference',''),
                request.form.get('state',''), int(request.form.get('merchandise_cents','')),
                int(request.form.get('transaction_count','')), request.form.get('sale_date',''),
                cookbook_campaign=(source == 'cookbook_external'), paperback_units=int(request.form.get('paperback_units','0') or '0'), hardcover_units=int(request.form.get('hardcover_units','0') or '0'))
            flash('External sales recorded. Entries are retained even after refunds.', 'success')
        except (ValueError, sqlite3.Error):
            flash('External sales could not be recorded. Check the reference, date and amounts.', 'error')
        return redirect(url_for('cookbook_preorders.state_sales'))
    return render_template('admin/commerce_state_sales.html', rows=store.state_sales_report(cfg['database']), reviews=store.jurisdiction_reviews(cfg['database']), states=US_STATES, money=money)


@bp.route('/admin/commerce/shipping/', methods=['GET','POST'])
@admin_access
def manage_shipping():
    cfg=settings()
    if not cfg['database']: abort(503)
    if request.method=='POST':
        expected=session.get('admin_csrf_token',''); submitted=request.form.get('csrf_token','')
        if not expected or not secrets.compare_digest(expected,submitted): abort(400)
        try:
            store.set_shipping_settings(cfg['database'],int(request.form.get('shipping_cents','')),int(request.form.get('threshold_cents','')))
            flash('Shipping settings saved for future orders.','success')
        except (ValueError,sqlite3.Error):
            flash('Shipping settings could not be saved.','error')
        return redirect(url_for('cookbook_preorders.manage_shipping'))
    return render_template('admin/commerce_shipping.html',shipping=store.shipping_settings(cfg['database']),money=money)
