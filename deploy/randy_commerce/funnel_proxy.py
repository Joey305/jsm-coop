"""Mount the isolated commerce sandbox on the existing RANDY receiver."""
import requests
from flask import Blueprint, Response, request

commerce_proxy = Blueprint('jsm_commerce_sandbox_proxy', __name__)

@commerce_proxy.route('/jsm-commerce/', defaults={'path': ''}, methods=['GET', 'POST'])
@commerce_proxy.route('/jsm-commerce/<path:path>', methods=['GET', 'POST'])
def proxy(path):
    # The backend accepts only its checkout, static assets and signed webhook.
    # Never trust a client-supplied forwarded prefix or hop-by-hop headers.
    excluded = {'host', 'content-length', 'connection', 'transfer-encoding',
                'x-forwarded-prefix', 'x-forwarded-host', 'x-forwarded-proto', 'x-forwarded-for'}
    headers = {k: v for k, v in request.headers if k.lower() not in excluded}
    headers['X-Forwarded-Prefix'] = '/jsm-commerce'
    try:
        upstream = requests.request(request.method, 'http://127.0.0.1:8799/' + path,
                                   params=request.args, data=request.get_data(), headers=headers,
                                   allow_redirects=False, timeout=60)
    except requests.RequestException:
        return Response('Sandbox temporarily unavailable', status=503, content_type='text/plain')
    omitted = {'content-encoding', 'content-length', 'transfer-encoding', 'connection'}
    return Response(upstream.content, upstream.status_code,
                    [(k, v) for k, v in upstream.headers.items() if k.lower() not in omitted])


@commerce_proxy.route('/cookbook-order/', defaults={'path': ''}, methods=['GET', 'POST'])
@commerce_proxy.route('/cookbook-order/<path:path>', methods=['GET', 'POST'])
def production_proxy(path):
    """Narrow production mount; the staged backend remains fail-closed."""
    checkout = 'books/diabetic-diets-2027/preorder'
    allowed = (path == checkout or path.startswith(checkout + '/') or
               path.startswith('static/') or
               (path == 'paypal/cookbooks/webhook/' and request.method == 'POST') or
               (path == 'internal/commerce/orders/' and request.method in ('GET', 'POST')) or
               (path in ('internal/commerce/login-attempt/', 'internal/commerce/login-code/') and request.method == 'POST'))
    if not allowed:
        return Response('Not found', status=404, content_type='text/plain')
    excluded = {'host', 'content-length', 'connection', 'transfer-encoding',
                'x-forwarded-prefix', 'x-forwarded-host', 'x-forwarded-proto', 'x-forwarded-for'}
    headers = {k: v for k, v in request.headers if k.lower() not in excluded}
    headers['X-Forwarded-Prefix'] = '/cookbook-order'
    try:
        upstream = requests.request(request.method, 'http://127.0.0.1:8801/' + path,
                                    params=request.args, data=request.get_data(), headers=headers,
                                    allow_redirects=False, timeout=60)
    except requests.RequestException:
        return Response('Checkout temporarily unavailable', status=503, content_type='text/plain')
    omitted = {'content-encoding', 'content-length', 'transfer-encoding', 'connection'}
    return Response(upstream.content, upstream.status_code,
                    [(k, v) for k, v in upstream.headers.items() if k.lower() not in omitted])
