"""Sandbox-only cookbook checkout. Production remains unavailable by design."""
import base64
import functools
import os
import secrets
from urllib.parse import urlparse

import psycopg
import requests
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from psycopg.types.json import Jsonb

import preorder_store as store

bp = Blueprint('cookbook_preorders', __name__)
API = 'https://api-m.sandbox.paypal.com'


def settings():
    config = current_app.config
    def cents(name):
        value = str(config.get(name, '')).strip()
        return int(value) if value.isdigit() else None
    return {
        'mode': config.get('COOKBOOK_PREORDER_MODE', 'disabled'),
        'database': config.get('COOKBOOK_PREORDER_DATABASE_URL', ''),
        'client': config.get('COOKBOOK_SANDBOX_PAYPAL_CLIENT_ID', ''),
        'secret': config.get('COOKBOOK_SANDBOX_PAYPAL_SECRET', ''),
        'webhook_id': config.get('COOKBOOK_SANDBOX_PAYPAL_WEBHOOK_ID', ''),
        'us_shipping': cents('COOKBOOK_US_SHIPPING_CENTS'),
        'ca_shipping': cents('COOKBOOK_CA_SHIPPING_CENTS'),
        'ca_additional': cents('COOKBOOK_CA_ADDITIONAL_CENTS'),
        'window': config.get('COOKBOOK_SHIPPING_WINDOW', '').strip(),
    }


def ready(cfg):
    return (cfg['mode'] == 'sandbox' and cfg['database'].startswith(('postgres://', 'postgresql://'))
            and bool(cfg['client'] and cfg['secret'] and cfg['webhook_id'] and cfg['window'])
            and cfg['us_shipping'] is not None
            and current_app.secret_key and current_app.secret_key != 'dev-change-me')


def csrf_token():
    return session.setdefault('cookbook_csrf', secrets.token_urlsafe(32))


def csrf_check():
    value = request.form.get('csrf_token', '')
    expected = session.get('cookbook_csrf', '')
    if not expected or not secrets.compare_digest(value, expected):
        abort(400)


def money(cents):
    return f'{cents // 100}.{cents % 100:02d}'


def token(cfg):
    response = requests.post(API + '/v1/oauth2/token', auth=(cfg['client'], cfg['secret']), data={'grant_type': 'client_credentials'}, timeout=15)
    response.raise_for_status()
    return response.json()['access_token']


def paypal(cfg, method, path, *, body=None, request_id=None):
    headers = {'Authorization': 'Bearer ' + token(cfg), 'Content-Type': 'application/json', 'Prefer': 'return=representation'}
    if request_id:
        headers['PayPal-Request-Id'] = request_id
    response = requests.request(method, API + path, headers=headers, json=body, timeout=25)
    response.raise_for_status()
    return response.json()


def paypal_body(order):
    items=[]
    cover_url = current_app.config['SITE_DOMAIN'].rstrip('/') + url_for('static', filename='images/cookbooks/diabetic-diets-cover.jpg')
    for sku, title in [('paperback','Diabetic Diets 2027 Paperback'),('hardcover','Diabetic Diets 2027 Hardcover')]:
        quantity=order[sku]
        if quantity:
            items.append({'name': title, 'sku': sku, 'quantity': str(quantity), 'category': 'PHYSICAL_GOODS', 'image_url': cover_url,
                          'unit_amount': {'currency_code':'USD','value':money(order[sku + '_unit_cents'])}})
    return {
        'intent': 'CAPTURE',
        'purchase_units': [{'reference_id':str(order['id']), 'custom_id':str(order['id']), 'description':'Cookbook preorder; ships ' + order['shipping_window'], 'items':items,
            'amount': {'currency_code':'USD','value':money(order['total_cents']), 'breakdown': {
                'item_total':{'currency_code':'USD','value':money(order['subtotal_cents'])},
                'shipping':{'currency_code':'USD','value':money(order['shipping_cents'])}}}}],
        'payment_source': {'paypal': {'experience_context': {
            'user_action':'CONTINUE', 'shipping_preference':'GET_FROM_FILE',
            'return_url':current_app.config['SITE_DOMAIN'].rstrip('/') + url_for('cookbook_preorders.approved'),
            'cancel_url':current_app.config['SITE_DOMAIN'].rstrip('/') + url_for('cookbook_preorders.cancelled')}}},
    }


def approval_link(payload):
    for link in payload.get('links', []):
        if link.get('rel') in ('payer-action', 'approve'):
            url=link.get('href',''); parsed=urlparse(url)
            if parsed.scheme == 'https' and parsed.hostname in ('www.sandbox.paypal.com','sandbox.paypal.com'):
                return url
    raise ValueError('PayPal did not provide a sandbox approval link')


def owned_order(cfg):
    order_id=session.get('cookbook_order_id')
    if not order_id:
        abort(404)
    with store.connect(cfg['database']) as conn:
        try:
            row=conn.execute('SELECT * FROM cookbook_preorders WHERE id=%s',(order_id,)).fetchone()
        except psycopg.Error:
            abort(404)
    if not row:
        abort(404)
    return row


def approved_shipping(payload, order):
    """Verify the provider's approval and return its complete destination.

    This is a sandbox review snapshot, not an address validation or a tax quote.
    """
    units = payload.get('purchase_units') or []
    if (payload.get('id') != order['paypal_order_id'] or payload.get('status') != 'APPROVED'
            or len(units) != 1 or units[0].get('custom_id') != str(order['id'])):
        raise ValueError('PayPal approval does not match reservation')
    amount = units[0].get('amount') or {}
    shipping = units[0].get('shipping') or {}
    address = shipping.get('address') or {}
    name = (shipping.get('name') or {}).get('full_name')
    fields = ('address_line_1', 'admin_area_2', 'admin_area_1', 'postal_code', 'country_code')
    if (amount.get('currency_code') != 'USD' or amount.get('value') != money(order['total_cents'])
            or address.get('country_code') != order['country'] or not name
            or any(not isinstance(address.get(key), str) or not address[key].strip() for key in fields)):
        raise ValueError('PayPal amount or shipping details do not match')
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
    if not ready(cfg):
        return render_template('cookbook_preorder_unavailable.html'), 503
    if request.method == 'GET':
        try:
            available=store.inventory(cfg['database'])
        except (psycopg.Error, RuntimeError):
            current_app.logger.exception('Cookbook preorder inventory unavailable')
            return render_template('cookbook_preorder_unavailable.html'),503
        return render_template('cookbook_preorder.html', available=available, cfg=cfg, prices=store.PRICES, money=money, csrf=csrf_token())
    csrf_check()
    if session.get('cookbook_order_id'):
        existing=owned_order(cfg)
        if existing['status'] == 'checkout_ready':
            flash('Please cancel your earlier checkout before starting a new one.','info')
            return redirect(url_for('cookbook_preorders.cancelled'))
        if existing['status'] in ('reserved','payment_uncertain'):
            return render_template('cookbook_preorder_review.html',order=existing),409
    try:
        paperback=int(request.form.get('paperback','0'))
        hardcover=int(request.form.get('hardcover','0'))
        country=request.form.get('country','')
        if country != 'US':
            raise ValueError('Preorders currently ship to United States addresses only.')
        order=store.create_reservation(cfg['database'], paperback, hardcover, country, cfg['us_shipping'], cfg['ca_shipping'], cfg['window'], cfg['ca_additional'])
    except (ValueError, store.InventoryError) as exc:
        flash(str(exc),'error')
        return redirect(url_for('cookbook_preorders.preorder'))
    except (psycopg.Error, RuntimeError):
        current_app.logger.exception('Could not reserve cookbook preorder')
        return render_template('cookbook_preorder_unavailable.html'),503
    try:
        result=paypal(cfg,'POST','/v2/checkout/orders',body=paypal_body(order),request_id=order['id'].hex+'-c')
        target=approval_link(result)
        paypal_id=result.get('id','')
        if not paypal_id or len(paypal_id)>100:
            raise ValueError('Invalid PayPal order ID')
        store.set_checkout(cfg['database'],order['id'],paypal_id)
    except (requests.RequestException, KeyError, ValueError, RuntimeError, psycopg.Error):
        current_app.logger.exception('Could not create sandbox PayPal order')
        try:
            store.cancel_unissued(cfg['database'],order['id'])
        except psycopg.Error:
            current_app.logger.exception('Could not release unissued preorder reservation')
        flash('PayPal checkout could not be started. Please try again.','error')
        return redirect(url_for('cookbook_preorders.preorder'))
    session['cookbook_order_id']=str(order['id'])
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
    if order['status'] != 'checkout_ready':
        return render_template('cookbook_preorder_review.html',order=order),409
    try:
        with store.connect(cfg['database']) as conn:
            order = conn.execute('SELECT * FROM cookbook_preorders WHERE id=%s FOR UPDATE', (order['id'],)).fetchone()
            if order['status'] != 'checkout_ready':
                return render_template('cookbook_preorder_review.html', order=order), 409
            remote = paypal(cfg, 'GET', '/v2/checkout/orders/' + order['paypal_order_id'])
            shipping = approved_shipping(remote, order)
            if order['approved_shipping'] and order['approved_shipping'] != shipping:
                raise ValueError('Shipping destination changed after review')
            conn.execute('UPDATE cookbook_preorders SET approved_shipping=%s WHERE id=%s', (Jsonb(shipping), order['id']))
    except (requests.RequestException, KeyError, ValueError, psycopg.Error):
        current_app.logger.warning('Sandbox preorder review could not be verified')
        return render_template('cookbook_preorder_review.html', order=order), 409
    return render_template('cookbook_preorder_confirm.html',order=order,shipping=shipping,csrf=csrf_token(),money=money)


def verified_capture(payload, order):
    if payload.get('id') != order['paypal_order_id'] or payload.get('status') != 'COMPLETED':
        raise ValueError('PayPal order is not complete')
    units=payload.get('purchase_units') or []
    if len(units)!=1 or units[0].get('custom_id') != str(order['id']):
        raise ValueError('PayPal order does not match reservation')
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
    if capture.get('status') != 'COMPLETED' or amount.get('currency_code') != 'USD' or amount.get('value') != money(order['total_cents']) or not capture.get('id'):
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
    # The row lock remains held during the provider call: concurrent callbacks
    # or admin changes cannot cause a second capture or release the allocation.
    with store.connect(cfg['database']) as conn:
        with conn.cursor() as cur:
            order=cur.execute('SELECT * FROM cookbook_preorders WHERE id=%s FOR UPDATE',(owned['id'],)).fetchone()
            if order['status'] in ('paid','shipped'):
                return redirect(url_for('cookbook_preorders.complete'))
            if order['status'] != 'checkout_ready':
                return render_template('cookbook_preorder_review.html',order=order),409
            try:
                remote=paypal(cfg,'GET','/v2/checkout/orders/'+order['paypal_order_id'])
                shipping = approved_shipping(remote, order)
                if not order['approved_shipping'] or shipping != order['approved_shipping']:
                    raise ValueError('Shipping destination was not reviewed or has changed')
            except (requests.RequestException, KeyError, ValueError):
                current_app.logger.warning('Sandbox preorder approval could not be verified')
                return render_template('cookbook_preorder_review.html',order=order),409
            try:
                captured=paypal(cfg,'POST','/v2/checkout/orders/'+order['paypal_order_id']+'/capture',body={},request_id=order['id'].hex+'-p')
                capture_id,buyer=verified_capture(captured,order)
            except (requests.RequestException, KeyError, ValueError):
                # Never free a reservation if payment may have succeeded.
                cur.execute("UPDATE cookbook_preorders SET status='payment_uncertain' WHERE id=%s",(order['id'],))
                current_app.logger.warning('Sandbox preorder capture requires reconciliation')
                return render_template('cookbook_preorder_review.html',order=order),409
            cur.execute("UPDATE cookbook_preorders SET status='paid',capture_id=%s,buyer=%s,paid_at=now() WHERE id=%s",(capture_id,Jsonb(buyer),order['id']))
    return redirect(url_for('cookbook_preorders.complete'))


@bp.get('/books/diabetic-diets-2027/preorder/complete/')
def complete():
    cfg=settings()
    if not ready(cfg): abort(503)
    order=owned_order(cfg)
    if order['status'] not in ('paid','shipped'):
        return render_template('cookbook_preorder_review.html',order=order),409
    return render_template('cookbook_preorder_complete.html',order=order,money=money)


@bp.route('/books/diabetic-diets-2027/preorder/cancelled/', methods=['GET','POST'])
def cancelled():
    cfg=settings()
    if not ready(cfg): abort(503)
    order=owned_order(cfg)
    if order['status'] in ('paid','shipped'):
        return redirect(url_for('cookbook_preorders.complete'))
    if request.method == 'GET':
        return render_template('cookbook_preorder_cancel.html',order=order,csrf=csrf_token())
    csrf_check()
    with store.connect(cfg['database']) as conn:
        with conn.cursor() as cur:
            locked=cur.execute('SELECT * FROM cookbook_preorders WHERE id=%s FOR UPDATE',(order['id'],)).fetchone()
            if not locked or locked['status'] != 'checkout_ready' or not locked['paypal_order_id']:
                return render_template('cookbook_preorder_review.html',order=order),409
            try:
                remote=paypal(cfg,'GET','/v2/checkout/orders/'+locked['paypal_order_id'])
                if remote.get('id') != locked['paypal_order_id'] or remote.get('status') not in ('CREATED','PAYER_ACTION_REQUIRED','APPROVED'):
                    raise ValueError('Payment status needs review')
            except (requests.RequestException,ValueError,KeyError):
                # If PayPal cannot confirm the state, keep the allocation.
                return render_template('cookbook_preorder_review.html',order=order),409
            cur.execute("UPDATE cookbook_preorders SET status='cancelled' WHERE id=%s",(order['id'],))
    session.pop('cookbook_order_id',None)
    flash('Your sandbox checkout was cancelled. No payment was taken through this checkout.','info')
    return redirect(url_for('cookbook_preorders.preorder'))


def reconcile_paid_order(cfg, order_id):
    """Check PayPal without initiating a new payment or freeing inventory."""
    if not ready(cfg):
        raise ValueError('Sandbox is not configured')
    with store.connect(cfg['database']) as conn:
        with conn.cursor() as cur:
            order=cur.execute('SELECT * FROM cookbook_preorders WHERE id=%s FOR UPDATE',(order_id,)).fetchone()
            if not order or order['status'] not in ('checkout_ready','payment_uncertain') or not order['paypal_order_id']:
                raise ValueError('Order cannot be reconciled')
            result=paypal(cfg,'GET','/v2/checkout/orders/'+order['paypal_order_id'])
            capture_id,buyer=verified_capture(result,order)
            cur.execute("UPDATE cookbook_preorders SET status='paid',capture_id=%s,buyer=%s,paid_at=now() WHERE id=%s",(capture_id,Jsonb(buyer),order['id']))


@bp.post('/paypal/cookbooks/webhook/')
def webhook():
    cfg=settings()
    if not ready(cfg): abort(503)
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
        current_app.logger.warning('Sandbox webhook verification unavailable')
        return '',503
    if result.get('verification_status')!='SUCCESS':
        return '',400
    if event.get('event_type') != 'PAYMENT.CAPTURE.COMPLETED':
        return '',204
    resource=event.get('resource') or {}
    provider_id=((resource.get('supplementary_data') or {}).get('related_ids') or {}).get('order_id','')
    if not provider_id:
        return '',400
    try:
        with store.connect(cfg['database']) as conn:
            row=conn.execute('SELECT id,status,capture_id FROM cookbook_preorders WHERE paypal_order_id=%s',(provider_id,)).fetchone()
        if not row:
            return '',204
        if row['status'] in ('paid','shipped'):
            return ('',204) if row['capture_id'] == resource.get('id') else ('',409)
        reconcile_paid_order(cfg,row['id'])
    except (requests.RequestException,KeyError,ValueError,psycopg.Error):
        current_app.logger.warning('Sandbox webhook reconciliation needs retry')
        return '',503
    return '',204


def release_pending_order(cfg, order_id):
    """Release only after checking PayPal; never release an uncertain capture."""
    if not ready(cfg):
        raise ValueError('Sandbox is not configured')
    with store.connect(cfg['database']) as conn:
        with conn.cursor() as cur:
            order=cur.execute('SELECT * FROM cookbook_preorders WHERE id=%s FOR UPDATE',(order_id,)).fetchone()
            if not order or order['status'] not in ('reserved','checkout_ready'):
                raise ValueError('This reservation cannot be released')
            if order['paypal_order_id']:
                remote=paypal(cfg,'GET','/v2/checkout/orders/'+order['paypal_order_id'])
                if remote.get('id') != order['paypal_order_id'] or remote.get('status') not in ('CREATED','PAYER_ACTION_REQUIRED','APPROVED'):
                    raise ValueError('Provider state requires reconciliation')
            cur.execute("UPDATE cookbook_preorders SET status='cancelled' WHERE id=%s",(order['id'],))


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
        try:
            if request.form.get('action')=='limits':
                store.set_limits(cfg['database'],int(request.form['paperback_limit']),int(request.form['hardcover_limit']),int(request.form['paperback_on_hand']),int(request.form['hardcover_on_hand']))
                flash('Preorder limits updated.','success')
            elif request.form.get('action')=='release':
                release_pending_order(cfg,request.form['order_id'])
                flash('Unpaid reservation released.','success')
            elif request.form.get('action')=='reconcile':
                reconcile_paid_order(cfg,request.form['order_id'])
                flash('Sandbox payment verified and order marked paid.','success')
            elif request.form.get('action')=='ship':
                store.mark_shipped(cfg['database'],request.form['order_id'],request.form.get('tracking',''))
                flash('Order marked shipped. Send the customer their tracking information separately.','success')
            else: abort(400)
        except (ValueError, KeyError, requests.RequestException, store.InventoryError, psycopg.Error):
            flash('The change could not be saved. Check limits, physical stock, and order status.','error')
        return redirect(url_for('cookbook_preorders.admin'))
    try:
        return render_template('admin/cookbook_preorders.html',inventory=store.inventory(cfg['database']),orders=store.orders(cfg['database']),money=money)
    except (psycopg.Error,RuntimeError):
        current_app.logger.exception('Cookbook preorder admin unavailable')
        return render_template('cookbook_preorder_unavailable.html'),503
