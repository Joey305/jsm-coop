"""Public, narrowly scoped bridge to the existing cookbook checkout."""
import hashlib
import hmac
import os

import requests
from flask import Blueprint, Response, current_app, request

bp = Blueprint('public_checkout_proxy', __name__)
PUBLIC_PATH = '/books/diabetic-diets-2027/preorder/'
UPSTREAM_PREFIX = '/cookbook-order'
UPSTREAM_ORIGIN = 'https://randy.rove-vernier.ts.net'


def public_marker(token):
    return hmac.new(token.encode(), b'jsm-public-checkout-v1', hashlib.sha256).hexdigest()


def translate(value):
    value = value.replace(UPSTREAM_ORIGIN + UPSTREAM_PREFIX + PUBLIC_PATH.rstrip('/'), PUBLIC_PATH.rstrip('/'))
    value = value.replace(UPSTREAM_PREFIX + PUBLIC_PATH.rstrip('/'), PUBLIC_PATH.rstrip('/'))
    return value.replace(UPSTREAM_PREFIX + '/', '/').replace(UPSTREAM_ORIGIN, 'https://jsmcoop.com')


@bp.route(PUBLIC_PATH, defaults={'step': ''}, methods=['GET', 'POST'])
@bp.route(PUBLIC_PATH + '<path:step>', methods=['GET', 'POST'])
def checkout(step):
    if current_app.config.get('COOKBOOK_PREORDER_MODE') in ('sandbox', 'production'):
        views = {'': 'preorder', 'quote/': 'quote_review', 'approved/': 'approved',
                 'capture/': 'capture', 'complete/': 'complete', 'cancelled/': 'cancelled'}
        if step not in views:
            return Response('Not found', status=404)
        return current_app.view_functions['cookbook_preorders.' + views[step]]()
    if not current_app.config.get('COOKBOOK_PUBLIC_CHECKOUT_ENABLED'):
        return Response('Preorders are not available.', status=503)
    allowed = {'', 'quote/', 'approved/', 'capture/', 'complete/', 'cancelled/'}
    if step not in allowed:
        return Response('Not found', status=404)
    token = os.environ.get('COMMERCE_BRIDGE_TOKEN', '')
    if len(token) != 64 or any(c not in '0123456789abcdef' for c in token):
        return Response('Checkout temporarily unavailable.', status=503)
    excluded = {'host','content-length','connection','transfer-encoding','accept-encoding',
                'authorization','x-jsm-public-checkout','x-forwarded-host','x-forwarded-proto',
                'x-forwarded-prefix','x-forwarded-for'}
    headers = {k:v for k,v in request.headers if k.lower() not in excluded}
    headers['X-JSM-Public-Checkout'] = public_marker(token)
    headers['Accept-Encoding'] = 'identity'
    try:
        upstream = requests.request(request.method, UPSTREAM_ORIGIN + UPSTREAM_PREFIX + PUBLIC_PATH + step,
                                    params=request.args, data=request.get_data(), headers=headers,
                                    allow_redirects=False, timeout=65)
    except requests.RequestException:
        return Response('Checkout temporarily unavailable.', status=503)
    response = Response(upstream.content, status=upstream.status_code)
    omitted = {'content-length','content-encoding','transfer-encoding','connection','set-cookie','location'}
    for key,value in upstream.headers.items():
        if key.lower() not in omitted:
            response.headers[key] = value
    if 'Location' in upstream.headers:
        response.headers['Location'] = translate(upstream.headers['Location'])
    if 'text/html' in upstream.headers.get('Content-Type',''):
        html = translate(upstream.content.decode('utf-8'))
        html = html.replace('/static/js/preorder.js?v=2', '/static/js/preorder.js?v=3')
        html = html.replace('/static/css/preorder.css?v=2', '/static/css/preorder.css?v=3')
        response.set_data(html.encode('utf-8'))
    for cookie in upstream.raw.headers.getlist('Set-Cookie'):
        response.headers.add('Set-Cookie', cookie.replace('Path=/cookbook-order/', 'Path=' + PUBLIC_PATH))
    response.headers['Cache-Control'] = 'no-store'
    return response
