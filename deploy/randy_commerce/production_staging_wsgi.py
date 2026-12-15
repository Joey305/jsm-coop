"""Production commerce boundary: checkout fails closed until explicitly qualified.

Provider webhooks and existing-order follow-up remain available independently
of the purchase gate once the production provider is configured.
"""
from werkzeug.middleware.proxy_fix import ProxyFix
from app import app
import cookbook_preorders as checkout

backend = ProxyFix(app.wsgi_app, x_for=0, x_proto=0, x_host=0, x_port=0, x_prefix=1)


def application(environ, start_response):
    path = environ.get('PATH_INFO', '')
    method = environ.get('REQUEST_METHOD', '')
    if path == '/healthz' and method == 'GET':
        start_response('200 OK', [('Content-Type', 'text/plain'), ('Cache-Control', 'no-store')])
        return [b'production commerce boundary active\n']
    if path.startswith('/admin') or path.startswith('/api'):
        start_response('404 Not Found', [('Content-Type', 'text/plain'), ('Cache-Control', 'no-store')])
        return [b'Not found.\n']
    with app.app_context():
        cfg = checkout.settings()
        configured = checkout.provider_ready(cfg)
        purchasing = checkout.ready(cfg)
    webhook = path == '/paypal/cookbooks/webhook/' and method == 'POST'
    followup = path in ('/books/diabetic-diets-2027/preorder/complete/', '/books/diabetic-diets-2027/preorder/cancelled/')
    checkout_path = path == '/books/diabetic-diets-2027/preorder' or path.startswith('/books/diabetic-diets-2027/preorder/')
    if cfg['mode'] == 'production' and ((configured and (webhook or followup or path.startswith('/static/'))) or (purchasing and (checkout_path or path.startswith('/static/')))):
        return backend(environ, start_response)
    start_response('503 Service Unavailable', [('Content-Type', 'text/plain'), ('Cache-Control', 'no-store')])
    return [b'Purchasing is not available.\n']
