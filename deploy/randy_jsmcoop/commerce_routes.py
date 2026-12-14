"""Private server-to-server commerce endpoints; never expose without TLS."""
import hmac
import os
from flask import Blueprint, jsonify, request
from . import commerce_store as store


def create_blueprint():
    bp = Blueprint('jsm_commerce', __name__, url_prefix='/jsm-coop/commerce')

    @bp.before_request
    def authenticate():
        token = os.environ.get('JSM_COMMERCE_API_TOKEN', '')
        if not token:
            return jsonify(error='Commerce service not configured'), 503
        if not hmac.compare_digest(request.headers.get('Authorization', ''), 'Bearer ' + token):
            return jsonify(error='Unauthorized'), 401
        if not os.environ.get('JSM_COMMERCE_DB_PATH'):
            return jsonify(error='Commerce service not configured'), 503
        if request.content_length and request.content_length > 16000:
            return jsonify(error='Request too large'), 413

    @bp.get('/catalog')
    def catalog():
        return jsonify(products=store.catalog(os.environ['JSM_COMMERCE_DB_PATH']))

    @bp.post('/orders')
    def order():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error='Invalid request'), 400
        key=request.headers.get('Idempotency-Key','')
        if not key:
            return jsonify(error='Idempotency-Key is required'), 400
        try:
            result = store.reserve(os.environ['JSM_COMMERCE_DB_PATH'], data.get('items'), data.get('customer'), idempotency_key=key)
        except store.Conflict as exc:
            return jsonify(error=str(exc)), 409
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        return jsonify(order=result), 201

    return bp
