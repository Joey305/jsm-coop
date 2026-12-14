"""Restricted entry point for the isolated RANDY PayPal sandbox."""
import base64
import hmac
import os
from app import app

application = app.wsgi_app

def restricted(environ, start_response):
    path = environ.get('PATH_INFO', '')
    if path == '/paypal/cookbooks/webhook/' and environ.get('REQUEST_METHOD') == 'POST':
        return application(environ, start_response)
    if path.startswith('/admin') or not (path.startswith('/books/diabetic-diets-2027/preorder') or path.startswith('/static/')):
        start_response('404 Not Found', [('Content-Type', 'text/plain'), ('Cache-Control', 'no-store')])
        return [b'Not found']
    expected_user = os.environ.get('COMMERCE_TEST_USER', '')
    expected_password = os.environ.get('COMMERCE_TEST_PASSWORD', '')
    try:
        scheme, encoded = environ.get('HTTP_AUTHORIZATION', '').split(' ', 1)
        user, password = base64.b64decode(encoded, validate=True).decode('utf-8').split(':', 1)
        authorized = (scheme.lower() == 'basic' and expected_user and expected_password
                      and hmac.compare_digest(user.encode(), expected_user.encode()) and hmac.compare_digest(password.encode(), expected_password.encode()))
    except (ValueError, UnicodeError):
        authorized = False
    if not authorized:
        start_response('401 Unauthorized', [('WWW-Authenticate', 'Basic realm="JSM sandbox", charset="UTF-8"'), ('Content-Type', 'text/plain'), ('Cache-Control', 'no-store')])
        return [b'Tester credentials required']
    return application(environ, start_response)

app.wsgi_app = restricted
