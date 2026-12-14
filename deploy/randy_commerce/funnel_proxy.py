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
