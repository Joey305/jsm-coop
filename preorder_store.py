"""Cookbook checkout adapter over the shared, persistent SQLite commerce store."""
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from deploy.randy_jsmcoop import commerce_store as commerce
from deploy.randy_jsmcoop.cookbook_inventory import connect

SKUS = ('paperback', 'hardcover')
PRICES = {'paperback': 3299, 'hardcover': 4499}
InventoryError = commerce.Conflict


def initialize(path):
    commerce.initialize(path)
    with closing(connect(path)) as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS product_details (
          product_id TEXT PRIMARY KEY REFERENCES products(id), description TEXT NOT NULL DEFAULT '', image_path TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS variant_details (
          sku TEXT PRIMARY KEY REFERENCES variants(sku), isbn TEXT NOT NULL DEFAULT '', tax_class TEXT NOT NULL DEFAULT 'taxable_goods');
        CREATE TABLE IF NOT EXISTS catalog_audit (
          id INTEGER PRIMARY KEY, sku TEXT NOT NULL, action TEXT NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tax_quotes (
          order_id TEXT PRIMARY KEY REFERENCES orders(id), quote_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS payments (
          order_id TEXT PRIMARY KEY REFERENCES orders(id), paypal_order_id TEXT UNIQUE,
          capture_id TEXT UNIQUE, approved_shipping TEXT, buyer TEXT, paid_at TEXT);
        CREATE TABLE IF NOT EXISTS notifications (
          id INTEGER PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id), kind TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
          created_at TEXT NOT NULL, UNIQUE(order_id,kind));
        CREATE TABLE IF NOT EXISTS notification_details (
          order_id TEXT NOT NULL REFERENCES orders(id), kind TEXT NOT NULL, message TEXT NOT NULL,
          PRIMARY KEY(order_id,kind));
        CREATE TABLE IF NOT EXISTS shipping_delays (
          id INTEGER PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
          revised_date TEXT NOT NULL, response_due TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'awaiting_response',
          details TEXT NOT NULL, created_at TEXT NOT NULL, responded_at TEXT, response_evidence TEXT);
        CREATE TABLE IF NOT EXISTS refunds (
          order_id TEXT PRIMARY KEY REFERENCES orders(id), status TEXT NOT NULL,
          amount_cents INTEGER NOT NULL, provider_refund_id TEXT UNIQUE, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS refund_adjustments (
          id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id), request_key TEXT NOT NULL UNIQUE,
          status TEXT NOT NULL CHECK(status IN ('in_progress','uncertain','completed')),
          merchandise_cents INTEGER NOT NULL CHECK(merchandise_cents >= 0),
          shipping_cents INTEGER NOT NULL CHECK(shipping_cents >= 0),
          tax_cents INTEGER NOT NULL CHECK(tax_cents >= 0),
          amount_cents INTEGER NOT NULL CHECK(amount_cents > 0), provider_refund_id TEXT UNIQUE,
          created_at TEXT NOT NULL, completed_at TEXT);
        CREATE TABLE IF NOT EXISTS fulfillment (
          order_id TEXT PRIMARY KEY REFERENCES orders(id), shipped_at TEXT, tracking_number TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS physical_stock (
          sku TEXT PRIMARY KEY REFERENCES variants(sku), on_hand INTEGER NOT NULL DEFAULT 0 CHECK(on_hand >= 0));
        INSERT OR IGNORE INTO physical_stock(sku) SELECT sku FROM variants;
        ''')
        columns = {row['name'] for row in db.execute('PRAGMA table_info(fulfillment)')}
        if 'carrier' not in columns:
            db.execute("ALTER TABLE fulfillment ADD COLUMN carrier TEXT NOT NULL DEFAULT ''")


def totals(paperback, hardcover, country, us_shipping, ca_shipping=None, ca_additional=0):
    if any(type(n) is not int or n < 0 or n > 100 for n in (paperback, hardcover)) or not paperback + hardcover:
        raise ValueError('Choose at least one book; quantities must be whole numbers.')
    if country != 'US':
        raise ValueError('Preorders currently ship to United States addresses only.')
    if type(us_shipping) is not int or us_shipping != 795:
        raise ValueError('Shipping rate is not configured.')
    subtotal = paperback * PRICES['paperback'] + hardcover * PRICES['hardcover']
    shipping = 0 if subtotal >= 8000 else 795
    return subtotal, shipping, subtotal + shipping


def create_reservation(path, paperback, hardcover, customer):
    if any(type(n) is not int or n < 0 or n > 100 for n in (paperback, hardcover)):
        raise ValueError('Invalid quantity')
    items = {sku: q for sku, q in zip(SKUS, (paperback, hardcover)) if q}
    order = commerce.reserve(path, items, customer)
    return get_order(path, order['id'])


def expire_pending(path):
    with closing(connect(path)) as db:
        db.execute("UPDATE orders SET status='cancelled' WHERE status='pending' AND expires_at <= ?", (datetime.now(timezone.utc).isoformat(),))


def get_order(path, order_id):
    expire_pending(path)
    with closing(connect(path)) as db:
        row = db.execute('''SELECT o.*, c.name, c.email, c.address_json, p.paypal_order_id, p.capture_id,
          p.approved_shipping, p.buyer, f.shipped_at, f.tracking_number, f.carrier FROM orders o
          JOIN customers c ON c.id=o.customer_id LEFT JOIN payments p ON p.order_id=o.id
          LEFT JOIN fulfillment f ON f.order_id=o.id WHERE o.id=?''', (str(order_id),)).fetchone()
        if row is None: return None
        result = dict(row)
        for key in ('approved_shipping','buyer'):
            result[key] = json.loads(result[key]) if result[key] else None
        result['address'] = json.loads(result.pop('address_json'))
        result['country'] = result['address']['country'].upper()
        result['created_at'] = datetime.fromisoformat(result['created_at'])
        result['status'] = 'shipped' if result['shipped_at'] else result['status']
        result['shipping_window'] = ''
        for sku in SKUS:
            result[sku] = 0
            result[sku + '_unit_cents'] = 0
        result['items'] = [dict(item) for item in db.execute('SELECT * FROM order_items WHERE order_id=? ORDER BY sku', (str(order_id),))]
        for item in result['items']:
            if item['sku'] in SKUS:
                result[item['sku']] = item['quantity']
                result[item['sku'] + '_unit_cents'] = item['unit_cents']
                result['shipping_window'] = item['fulfillment_commitment']
        quote = db.execute('SELECT quote_json FROM tax_quotes WHERE order_id=?', (str(order_id),)).fetchone()
        result['tax_quote'] = json.loads(quote['quote_json']) if quote else None
        return result


def set_checkout(path, order_id, paypal_id):
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            row = db.execute("SELECT status,expires_at,total_cents,tax_cents FROM orders WHERE id=?", (str(order_id),)).fetchone()
            if not row or row['status'] != 'pending' or row['tax_cents'] is None or row['total_cents'] is None or row['expires_at'] <= datetime.now(timezone.utc).isoformat():
                raise ValueError('Reservation or tax quote no longer available')
            db.execute('INSERT INTO payments(order_id,paypal_order_id) VALUES (?,?)', (str(order_id),paypal_id))
            db.commit()
        except BaseException:
            db.rollback(); raise


def cancel_unissued(path, order_id):
    with closing(connect(path)) as db:
        db.execute("UPDATE orders SET status='cancelled' WHERE id=? AND status='pending' AND NOT EXISTS (SELECT 1 FROM payments WHERE order_id=orders.id)", (str(order_id),))


def inventory(path):
    expire_pending(path)
    with closing(connect(path)) as db:
        result = {}
        marker_exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deployment_identity'").fetchone()
        is_production = bool(marker_exists and db.execute("SELECT 1 FROM deployment_identity WHERE environment='production'").fetchone())
        external = db.execute('SELECT COALESCE(SUM(paperback_units),0),COALESCE(SUM(hardcover_units),0) FROM external_sales WHERE cookbook_campaign=1').fetchone() if is_production else (0,0)
        for index, sku in enumerate(SKUS):
            row = db.execute('''SELECT v.capacity, COALESCE(s.on_hand,0) AS on_hand,
              COALESCE((SELECT SUM(i.quantity) FROM order_items i JOIN orders o ON o.id=i.order_id
              WHERE i.sku=v.sku AND o.status IN ('pending','capture_in_progress','payment_uncertain','paid','refunded')),0) AS used
              FROM variants v LEFT JOIN physical_stock s ON s.sku=v.sku WHERE v.sku=?''', (sku,)).fetchone()
            if not row: raise RuntimeError('Inventory not initialized')
            limit = min(row['capacity'], (100,25)[index]) if is_production else row['capacity']
            used = row['used'] + external[index]
            result[sku] = {'limit':limit, 'reserved':used, 'remaining':max(0,limit-used), 'on_hand':row['on_hand']}
        return result


def prices(path):
    return {v['sku']:v['price_cents'] for v in commerce.catalog(path) if v['sku'] in SKUS}


def set_limits(path, paperback, hardcover, paperback_on_hand, hardcover_on_hand):
    if any(type(x) is not int or x < 0 for x in (paperback,hardcover,paperback_on_hand,hardcover_on_hand)):
        raise ValueError('Invalid inventory')
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            marker_exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deployment_identity'").fetchone()
            is_production = bool(marker_exists and db.execute("SELECT 1 FROM deployment_identity WHERE environment='production'").fetchone())
            external = db.execute('SELECT COALESCE(SUM(paperback_units),0),COALESCE(SUM(hardcover_units),0) FROM external_sales WHERE cookbook_campaign=1').fetchone() if is_production else (0,0)
            for index, (sku, limit, stock) in enumerate(zip(SKUS, (paperback,hardcover), (paperback_on_hand,hardcover_on_hand))):
                used = db.execute("SELECT COALESCE(SUM(i.quantity),0) FROM order_items i JOIN orders o ON o.id=i.order_id WHERE i.sku=? AND o.status IN ('pending','capture_in_progress','payment_uncertain','paid','refunded')", (sku,)).fetchone()[0] + external[index]
                if limit < used: raise InventoryError('Limit below allocated inventory')
                if is_production and limit > (100,25)[index]: raise InventoryError('Limit exceeds approved campaign allocation')
                db.execute('UPDATE variants SET capacity=? WHERE sku=?', (limit,sku))
                db.execute('INSERT INTO physical_stock(sku,on_hand) VALUES (?,?) ON CONFLICT(sku) DO UPDATE SET on_hand=excluded.on_hand', (sku,stock))
            db.commit()
        except BaseException:
            db.rollback(); raise


def orders(path):
    with closing(connect(path)) as db:
        ids = [row['id'] for row in db.execute('SELECT id FROM orders ORDER BY created_at DESC LIMIT 500')]
    return [get_order(path, order_id) for order_id in ids]


def mark_shipped(path, order_id, tracking, carrier=''):
    tracking = tracking.strip()
    carrier = carrier.strip()
    if len(tracking) > 100 or len(carrier) > 100: raise ValueError('Carrier or tracking too long')
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            row = db.execute("SELECT status FROM orders WHERE id=?", (str(order_id),)).fetchone()
            if not row or row['status'] != 'paid' or db.execute('SELECT 1 FROM fulfillment WHERE order_id=?',(str(order_id),)).fetchone():
                raise ValueError('Only unshipped paid orders can be shipped')
            if db.execute("SELECT 1 FROM refunds WHERE order_id=? AND status IN ('in_progress','uncertain','pending')", (str(order_id),)).fetchone():
                raise ValueError('A refund is awaiting resolution')
            if db.execute("SELECT 1 FROM shipping_delays WHERE order_id=? AND status != 'consented'", (str(order_id),)).fetchone():
                raise ValueError('A delay response or cancellation remains unresolved')
            for item in db.execute('SELECT sku,quantity FROM order_items WHERE order_id=?',(str(order_id),)).fetchall():
                result = db.execute('UPDATE physical_stock SET on_hand=on_hand-? WHERE sku=? AND on_hand>=?', (item['quantity'],item['sku'],item['quantity']))
                if result.rowcount != 1: raise InventoryError('Insufficient physical stock')
            db.execute('INSERT INTO fulfillment(order_id,shipped_at,tracking_number,carrier) VALUES (?,?,?,?)',(str(order_id),datetime.now(timezone.utc).isoformat(),tracking,carrier))
            db.execute("INSERT OR IGNORE INTO notifications(order_id,kind,created_at) VALUES (?,'shipment_confirmation',?)",(str(order_id),datetime.now(timezone.utc).isoformat()))
            db.commit()
        except BaseException:
            db.rollback(); raise



def queue_shipping_delay(path, order_id, message, revised_date, response_due):
    message = message.strip()
    if not message or len(message) > 1000:
        raise ValueError('A shipping update of up to 1000 characters is required')
    revised = date.fromisoformat(revised_date)
    deadline = date.fromisoformat(response_due)
    if deadline > revised:
        raise ValueError('The response deadline must not follow the revised shipping date')
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            row = db.execute("SELECT o.status,f.order_id AS shipped FROM orders o LEFT JOIN fulfillment f ON f.order_id=o.id WHERE o.id=?", (str(order_id),)).fetchone()
            if not row or row['status'] != 'paid' or row['shipped']:
                raise ValueError('Order must be paid and unshipped')
            now = datetime.now(timezone.utc).isoformat()
            cur = db.execute("INSERT INTO shipping_delays(order_id,revised_date,response_due,details,created_at) VALUES (?,?,?,?,?)", (str(order_id),revised.isoformat(),deadline.isoformat(),message,now))
            kind = 'shipping_delay:' + str(cur.lastrowid)
            notice = (message + '\nRevised expected shipping date: ' + revised.isoformat() +
                      '. Please respond by ' + deadline.isoformat() +
                      ' to consent to the delay or cancel for a full refund. Contact us using the support address below.')
            db.execute('INSERT INTO notification_details(order_id,kind,message) VALUES (?,?,?)', (str(order_id),kind,notice))
            db.execute('INSERT INTO notifications(order_id,kind,created_at) VALUES (?,?,?)', (str(order_id),kind,now))
            db.commit()
            return cur.lastrowid
        except BaseException:
            db.rollback(); raise


def record_delay_response(path, delay_id, response, evidence):
    evidence = evidence.strip()
    if response not in ('consented', 'cancel_requested') or not evidence or len(evidence) > 1000:
        raise ValueError('Record the customer response and supporting evidence')
    with closing(connect(path)) as db:
        changed = db.execute("UPDATE shipping_delays SET status=?,responded_at=?,response_evidence=? WHERE id=? AND status='awaiting_response'", (response,datetime.now(timezone.utc).isoformat(),evidence,int(delay_id))).rowcount
        if changed != 1: raise ValueError('Delay response was already recorded or is unavailable')


def shipping_delay_history(path):
    with closing(connect(path)) as db:
        return [dict(row) for row in db.execute('SELECT * FROM shipping_delays ORDER BY id DESC LIMIT 500')]


def save_review(path, order_id, shipping):
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            row = db.execute("SELECT o.status,p.approved_shipping FROM orders o JOIN payments p ON p.order_id=o.id WHERE o.id=?",(str(order_id),)).fetchone()
            if not row or row['status'] != 'pending': raise ValueError('Order no longer pending')
            if row['approved_shipping'] and json.loads(row['approved_shipping']) != shipping: raise ValueError('Address changed')
            db.execute('UPDATE payments SET approved_shipping=? WHERE order_id=?',(json.dumps(shipping),str(order_id)))
            db.commit()
        except BaseException:
            db.rollback(); raise


def begin_capture(path, order_id, shipping):
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            row=db.execute('''SELECT o.status,o.expires_at,p.approved_shipping FROM orders o JOIN payments p ON p.order_id=o.id JOIN tax_quotes q ON q.order_id=o.id WHERE o.id=?''',(str(order_id),)).fetchone()
            if not row or row['status'] != 'pending' or row['expires_at'] <= datetime.now(timezone.utc).isoformat() or not row['approved_shipping'] or json.loads(row['approved_shipping']) != shipping:
                raise ValueError('Order not available for capture')
            db.execute("UPDATE orders SET status='capture_in_progress' WHERE id=?",(str(order_id),))
            db.commit()
        except BaseException:
            db.rollback(); raise


def mark_uncertain(path, order_id):
    with closing(connect(path)) as db:
        db.execute("UPDATE orders SET status='payment_uncertain' WHERE id=? AND status='capture_in_progress'", (str(order_id),))


def mark_paid(path, order_id, capture_id, buyer):
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            row=db.execute('SELECT status FROM orders WHERE id=?',(str(order_id),)).fetchone()
            if not row or row['status'] not in ('capture_in_progress','payment_uncertain'):
                raise ValueError('Order cannot be marked paid')
            db.execute('UPDATE payments SET capture_id=?,buyer=?,paid_at=? WHERE order_id=?',(capture_id,json.dumps(buyer),datetime.now(timezone.utc).isoformat(),str(order_id)))
            db.execute("UPDATE orders SET status='paid' WHERE id=?",(str(order_id),))
            db.executemany("INSERT OR IGNORE INTO notifications(order_id,kind,created_at) VALUES (?,?,?)", [(str(order_id), kind, datetime.now(timezone.utc).isoformat()) for kind in ('order_confirmation', 'admin_order_confirmation')])
            db.commit()
        except BaseException:
            db.rollback(); raise


def cancel_pending(path, order_id):
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            changed=db.execute("UPDATE orders SET status='cancelled' WHERE id=? AND status='pending'",(str(order_id),)).rowcount
            if not changed: raise ValueError('Cannot cancel this order')
            db.execute("INSERT OR IGNORE INTO notifications(order_id,kind,created_at) VALUES (?,'cancellation_confirmation',?)", (str(order_id),datetime.now(timezone.utc).isoformat()))
            db.commit()
        except BaseException:
            db.rollback(); raise


def by_paypal(path, paypal_id):
    with closing(connect(path)) as db:
        row=db.execute('SELECT order_id FROM payments WHERE paypal_order_id=?',(paypal_id,)).fetchone()
    return get_order(path,row['order_id']) if row else None


def begin_refund(path, order_id):
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            row = db.execute("SELECT o.status,o.total_cents,p.capture_id FROM orders o JOIN payments p ON p.order_id=o.id WHERE o.id=?", (str(order_id),)).fetchone()
            if not row or row['status'] != 'paid' or not row['capture_id']:
                raise ValueError('Only a captured payment can be refunded')
            if db.execute('SELECT 1 FROM refund_adjustments WHERE order_id=?', (str(order_id),)).fetchone():
                raise ValueError('Existing partial refunds require balance review')
            db.execute("INSERT INTO refunds(order_id,status,amount_cents,created_at) VALUES (?,'in_progress',?,?)", (str(order_id), row['total_cents'], datetime.now(timezone.utc).isoformat()))
            db.commit()
            return dict(row)
        except BaseException:
            db.rollback(); raise


def finish_refund(path, order_id, refund_id):
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            changed = db.execute("UPDATE refunds SET status='completed',provider_refund_id=? WHERE order_id=? AND status IN ('in_progress','uncertain','pending') AND (provider_refund_id IS NULL OR provider_refund_id=?)", (refund_id, str(order_id), refund_id)).rowcount
            if changed != 1:
                prior = db.execute("SELECT provider_refund_id FROM refunds WHERE order_id=? AND status='completed'", (str(order_id),)).fetchone()
                if not prior or prior['provider_refund_id'] != refund_id: raise ValueError('Refund is not in progress')
            db.execute("UPDATE orders SET status='refunded' WHERE id=? AND status='paid'", (str(order_id),))
            db.execute("INSERT OR IGNORE INTO notifications(order_id,kind,created_at) VALUES (?,'refund_confirmation',?)",(str(order_id),datetime.now(timezone.utc).isoformat()))
            db.commit()
        except BaseException:
            db.rollback(); raise


def record_verified_full_refund(path, capture_id, refund_id, amount_cents):
    """Record a verified full provider refund without restocking inventory."""
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            row = db.execute("SELECT o.id,o.status,o.total_cents FROM orders o JOIN payments p ON p.order_id=o.id WHERE p.capture_id=?", (capture_id,)).fetchone()
            if not row:
                db.commit()
                return False
            if row['status'] not in ('paid', 'refunded') or row['total_cents'] != amount_cents:
                raise ValueError('Refund requires manual reconciliation')
            if db.execute('SELECT 1 FROM refund_adjustments WHERE order_id=?', (row['id'],)).fetchone():
                raise ValueError('Refund requires partial balance reconciliation')
            existing = db.execute('SELECT * FROM refunds WHERE order_id=?', (row['id'],)).fetchone()
            if existing and existing['status'] == 'completed':
                if existing['provider_refund_id'] != refund_id: raise ValueError('Conflicting refund')
                db.commit()
                return True
            if existing and (existing['status'] not in ('in_progress', 'uncertain', 'pending') or existing['amount_cents'] != amount_cents or (existing['provider_refund_id'] and existing['provider_refund_id'] != refund_id)):
                raise ValueError('Refund requires manual reconciliation')
            if existing:
                db.execute("UPDATE refunds SET status='completed',provider_refund_id=? WHERE order_id=?", (refund_id,row['id']))
            else:
                db.execute("INSERT INTO refunds(order_id,status,amount_cents,provider_refund_id,created_at) VALUES (?,'completed',?,?,?)", (row['id'],amount_cents,refund_id,datetime.now(timezone.utc).isoformat()))
            db.execute("UPDATE orders SET status='refunded' WHERE id=? AND status='paid'", (row['id'],))
            db.execute("INSERT OR IGNORE INTO notifications(order_id,kind,created_at) VALUES (?,'refund_confirmation',?)", (row['id'],datetime.now(timezone.utc).isoformat()))
            db.commit()
            return True
        except BaseException:
            db.rollback(); raise


def begin_partial_refund(path, order_id, request_key, merchandise_cents, shipping_cents, tax_cents):
    import uuid
    parts = (merchandise_cents, shipping_cents, tax_cents)
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,100}', request_key or '') or any(type(n) is not int or n < 0 for n in parts) or not sum(parts):
        raise ValueError('Invalid refund request')
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            existing = db.execute('SELECT * FROM refund_adjustments WHERE request_key=?', (request_key,)).fetchone()
            if existing:
                if existing['order_id'] != str(order_id) or tuple(existing[k] for k in ('merchandise_cents','shipping_cents','tax_cents')) != parts:
                    raise ValueError('Refund key already used for another request')
                db.commit(); return dict(existing), False
            row = db.execute("SELECT o.status,o.subtotal_cents,o.shipping_cents,o.tax_cents,o.total_cents,p.capture_id FROM orders o JOIN payments p ON p.order_id=o.id WHERE o.id=?", (str(order_id),)).fetchone()
            if not row or row['status'] != 'paid' or not row['capture_id'] or db.execute('SELECT 1 FROM refunds WHERE order_id=?', (str(order_id),)).fetchone():
                raise ValueError('Refund requires manual review')
            if db.execute("SELECT 1 FROM refund_adjustments WHERE order_id=? AND status IN ('in_progress','uncertain')", (str(order_id),)).fetchone():
                raise ValueError('A refund is awaiting reconciliation')
            prior = db.execute("SELECT COALESCE(SUM(merchandise_cents),0),COALESCE(SUM(shipping_cents),0),COALESCE(SUM(tax_cents),0) FROM refund_adjustments WHERE order_id=? AND status='completed'", (str(order_id),)).fetchone()
            limits = (row['subtotal_cents'],row['shipping_cents'],row['tax_cents'])
            if any(type(n) is not int or n < 0 for n in limits) or type(row['total_cents']) is not int:
                raise ValueError('Original order totals are unavailable')
            if any(prior[i]+parts[i] > limits[i] for i in range(3)) or sum(parts)+sum(prior) > row['total_cents']:
                raise ValueError('Refund exceeds the remaining balance')
            refund_id = str(uuid.uuid4())
            db.execute("INSERT INTO refund_adjustments(id,order_id,request_key,status,merchandise_cents,shipping_cents,tax_cents,amount_cents,created_at) VALUES (?,?,?,'in_progress',?,?,?,?,?)", (refund_id,str(order_id),request_key,*parts,sum(parts),datetime.now(timezone.utc).isoformat()))
            result = dict(db.execute('SELECT * FROM refund_adjustments WHERE id=?', (refund_id,)).fetchone())
            result['capture_id'] = row['capture_id']
            db.commit(); return result, True
        except BaseException:
            db.rollback(); raise


def finish_partial_refund(path, refund_id, provider_id):
    if not re.fullmatch(r'[A-Za-z0-9]{1,100}', provider_id or ''): raise ValueError('Invalid provider refund')
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            row = db.execute('SELECT * FROM refund_adjustments WHERE id=?', (str(refund_id),)).fetchone()
            if not row: raise ValueError('Refund is not recorded')
            if row['status'] == 'completed':
                if row['provider_refund_id'] != provider_id: raise ValueError('Conflicting refund')
                db.commit(); return
            if row['status'] not in ('in_progress','uncertain'): raise ValueError('Refund is not pending')
            now=datetime.now(timezone.utc).isoformat()
            db.execute("UPDATE refund_adjustments SET status='completed',provider_refund_id=?,completed_at=? WHERE id=?", (provider_id,now,str(refund_id)))
            refunded=db.execute("SELECT COALESCE(SUM(amount_cents),0) FROM refund_adjustments WHERE order_id=? AND status='completed'", (row['order_id'],)).fetchone()[0]
            total=db.execute('SELECT total_cents FROM orders WHERE id=?',(row['order_id'],)).fetchone()[0]
            if refunded > total: raise ValueError('Refund exceeds captured total')
            if refunded == total: db.execute("UPDATE orders SET status='refunded' WHERE id=? AND status='paid'", (row['order_id'],))
            db.execute('INSERT OR IGNORE INTO notifications(order_id,kind,created_at) VALUES (?,?,?)', (row['order_id'],'partial_refund:'+str(refund_id),now))
            db.commit()
        except BaseException:
            db.rollback(); raise


def uncertain_partial_refund(path, refund_id):
    with closing(connect(path)) as db:
        db.execute("UPDATE refund_adjustments SET status='uncertain' WHERE id=? AND status='in_progress'", (str(refund_id),))


def partial_refund(path, refund_id):
    with closing(connect(path)) as db:
        row=db.execute('SELECT a.*,p.capture_id FROM refund_adjustments a JOIN payments p ON p.order_id=a.order_id WHERE a.id=?',(str(refund_id),)).fetchone()
        return dict(row) if row else None


def partial_refund_by_request(path, request_key):
    with closing(connect(path)) as db:
        row=db.execute('SELECT * FROM refund_adjustments WHERE request_key=?',(str(request_key),)).fetchone()
        return dict(row) if row else None


def partial_refund_history(path):
    with closing(connect(path)) as db:
        return [dict(row) for row in db.execute('SELECT * FROM refund_adjustments ORDER BY created_at DESC LIMIT 500')]


def known_partial_refund(path, capture_id, provider_id, amount_cents):
    with closing(connect(path)) as db:
        row=db.execute('SELECT a.amount_cents,a.status FROM refund_adjustments a JOIN payments p ON p.order_id=a.order_id WHERE p.capture_id=? AND a.provider_refund_id=?',(capture_id,provider_id)).fetchone()
        if not row: return False
        if row['status'] != 'completed' or row['amount_cents'] != amount_cents: raise ValueError('Conflicting refund')
        return True


def uncertain_refund(path, order_id):
    with closing(connect(path)) as db:
        db.execute("UPDATE refunds SET status='uncertain' WHERE order_id=? AND status='in_progress'", (str(order_id),))


def pending_refund(path, order_id, provider_id):
    if not re.fullmatch(r'[A-Za-z0-9]{1,100}', provider_id or ''):
        raise ValueError('Invalid PayPal refund ID')
    with closing(connect(path)) as db:
        changed = db.execute("UPDATE refunds SET status='pending',provider_refund_id=? WHERE order_id=? AND status IN ('in_progress','uncertain','pending') AND (provider_refund_id IS NULL OR provider_refund_id=?)", (provider_id,str(order_id),provider_id)).rowcount
        if changed != 1:
            raise ValueError('Refund requires reconciliation')


def save_tax_quote(path, order_id, quote):
    tax=quote.get('tax_cents')
    if type(tax) is not int or tax < 0 or not all(quote.get(key) for key in ('jurisdiction','source','version')):
        raise ValueError('Invalid tax quote')
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            row=db.execute("SELECT status,expires_at,subtotal_cents,shipping_cents FROM orders WHERE id=?",(str(order_id),)).fetchone()
            if not row or row['status'] != 'pending' or row['expires_at'] <= datetime.now(timezone.utc).isoformat():
                raise ValueError('Order no longer available')
            db.execute('INSERT INTO tax_quotes VALUES (?,?)',(str(order_id),json.dumps(quote)))
            db.execute('UPDATE orders SET tax_cents=?,total_cents=? WHERE id=?',(tax,row['subtotal_cents']+row['shipping_cents']+tax,str(order_id)))
            db.commit()
        except BaseException:
            db.rollback(); raise


def deliver_notification(path, notification_id, transport):
    """Claim a notification and pass a stable idempotency key to a transport.

    Interrupted sends stay in 'sending' for operator review: automatic retry
    cannot guarantee exactly-once delivery without a provider idempotency API.
    """
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            row=db.execute("SELECT * FROM notifications WHERE id=? AND status='pending'",(notification_id,)).fetchone()
            if not row: raise ValueError('Notification is not pending')
            db.execute("UPDATE notifications SET status='sending',attempts=attempts+1 WHERE id=?",(notification_id,))
            db.commit()
        except BaseException:
            db.rollback(); raise
    order=get_order(path,row['order_id'])
    try:
        transport(kind=row['kind'],order=order,idempotency_key='commerce-notification-'+str(notification_id))
    except Exception:
        with closing(connect(path)) as db:
            db.execute("UPDATE notifications SET status='uncertain' WHERE id=? AND status='sending'",(notification_id,))
        raise
    with closing(connect(path)) as db:
        db.execute("UPDATE notifications SET status='sent' WHERE id=? AND status='sending'",(notification_id,))


def create_cart_reservation(path, items, customer, *, controlled=False):
    reservation = commerce.reserve(path, items, customer, controlled=controlled)
    return get_order(path, reservation['id'])


def product_catalog(path, include_inactive=False):
    expire_pending(path)
    with closing(connect(path)) as db:
        query = """SELECT v.*,p.name AS product_name,p.active AS product_active,
          COALESCE(d.description,'') AS description,COALESCE(d.image_path,'') AS image_path,
          COALESCE(vd.isbn,'') AS isbn,COALESCE(vd.tax_class,'taxable_goods') AS tax_class,
          COALESCE(s.on_hand,0) AS on_hand,
          COALESCE((SELECT SUM(i.quantity) FROM order_items i JOIN orders o ON o.id=i.order_id
          WHERE i.sku=v.sku AND o.status IN ('pending','capture_in_progress','payment_uncertain','paid','refunded')),0) AS allocated
          FROM variants v JOIN products p ON p.id=v.product_id
          LEFT JOIN product_details d ON d.product_id=p.id LEFT JOIN variant_details vd ON vd.sku=v.sku
          LEFT JOIN physical_stock s ON s.sku=v.sku"""
        if not include_inactive: query += ' WHERE v.active=1 AND p.active=1'
        return [dict(row) for row in db.execute(query + ' ORDER BY p.name,v.name')]


def save_product(path, *, product_id, product_name, sku, variant_name, price_cents, capacity,
                 purchase_type, commitment, on_hand, description='', image_path='', isbn='', active=True):
    # Only taxable tangible goods and the existing US shipping policy are supported.
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', product_id) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', sku):
        raise ValueError('Use letters, numbers, hyphens or underscores for product ID and SKU')
    if not all(isinstance(v,str) and v.strip() and len(v)<=200 for v in (product_name,variant_name,commitment)):
        raise ValueError('Name, variant and fulfillment commitment are required')
    if any(type(x) is not int or x < 0 or x > 10000000 for x in (price_cents,capacity,on_hand)) or price_cents==0:
        raise ValueError('Enter valid price and inventory')
    if purchase_type not in ('retail','preorder') or type(active) is not bool:
        raise ValueError('Invalid availability')
    if len(description)>2000 or len(isbn)>30 or len(image_path)>300 or (image_path and (not image_path.startswith('/static/') or '..' in image_path or '?' in image_path or '#' in image_path)):
        raise ValueError('Invalid product details')
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            old=db.execute('SELECT product_id FROM variants WHERE sku=?',(sku,)).fetchone()
            if old and old['product_id']!=product_id: raise ValueError('SKU belongs to another product')
            used=db.execute("SELECT COALESCE(SUM(i.quantity),0) FROM order_items i JOIN orders o ON o.id=i.order_id WHERE i.sku=? AND o.status IN ('pending','capture_in_progress','payment_uncertain','paid','refunded')",(sku,)).fetchone()[0]
            if capacity < used: raise InventoryError('Capacity cannot be below existing commitments')
            if purchase_type == 'retail':
                unshipped=db.execute("SELECT COALESCE(SUM(i.quantity),0) FROM order_items i JOIN orders o ON o.id=i.order_id LEFT JOIN fulfillment f ON f.order_id=o.id WHERE i.sku=? AND o.status IN ('pending','capture_in_progress','payment_uncertain','paid','refunded') AND f.order_id IS NULL",(sku,)).fetchone()[0]
                if capacity - used > max(0,on_hand - unshipped): raise InventoryError('Retail capacity exceeds uncommitted physical stock')
            db.execute('INSERT INTO products(id,name) VALUES (?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name',(product_id,product_name.strip()))
            db.execute('INSERT INTO product_details VALUES (?,?,?) ON CONFLICT(product_id) DO UPDATE SET description=excluded.description,image_path=excluded.image_path',(product_id,description.strip(),image_path))
            db.execute('''INSERT INTO variants(sku,product_id,name,price_cents,capacity,purchase_type,fulfillment_commitment,active)
              VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(sku) DO UPDATE SET name=excluded.name,price_cents=excluded.price_cents,
              capacity=excluded.capacity,purchase_type=excluded.purchase_type,fulfillment_commitment=excluded.fulfillment_commitment,active=excluded.active''',
              (sku,product_id,variant_name.strip(),price_cents,capacity,purchase_type,commitment.strip(),int(active)))
            db.execute("INSERT INTO variant_details(sku,isbn,tax_class) VALUES (?,?,'taxable_goods') ON CONFLICT(sku) DO UPDATE SET isbn=excluded.isbn",(sku,isbn.strip()))
            db.execute('INSERT INTO physical_stock(sku,on_hand) VALUES (?,?) ON CONFLICT(sku) DO UPDATE SET on_hand=excluded.on_hand',(sku,on_hand))
            details={'product_id':product_id,'price_cents':price_cents,'capacity':capacity,'allocated':used,'purchase_type':purchase_type,'on_hand':on_hand,'active':active}
            db.execute('INSERT INTO catalog_audit(sku,action,details,created_at) VALUES (?,?,?,?)',(sku,'update' if old else 'create',json.dumps(details),datetime.now(timezone.utc).isoformat()))
            db.commit()
        except BaseException:
            db.rollback(); raise


def shipping_settings(path):
    with closing(connect(path)) as db:
        values={row['key']:row['value'] for row in db.execute('SELECT key,value FROM commerce_settings')}
    if set(values) != {'shipping_cents','free_shipping_threshold_cents'}:
        raise RuntimeError('Shipping settings unavailable')
    return values


def set_shipping_settings(path, shipping_cents, free_shipping_threshold_cents):
    if any(type(value) is not int or not 0 <= value <= 10000000 for value in (shipping_cents,free_shipping_threshold_cents)):
        raise ValueError('Invalid shipping settings')
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            for key,value in (('shipping_cents',shipping_cents),('free_shipping_threshold_cents',free_shipping_threshold_cents)):
                db.execute('UPDATE commerce_settings SET value=? WHERE key=?',(value,key))
            db.execute('INSERT INTO catalog_audit(sku,action,details,created_at) VALUES (?,?,?,?)',('', 'shipping_settings', json.dumps({'shipping_cents':shipping_cents,'free_shipping_threshold_cents':free_shipping_threshold_cents}),datetime.now(timezone.utc).isoformat()))
            db.commit()
        except BaseException:
            db.rollback(); raise


def report_rows(path, *, start=None, end=None, status=None, sku=None, jurisdiction=None):
    """Stream order-level financial snapshots; customer details are omitted."""
    clauses=[]; values=[]
    if start:
        date.fromisoformat(start)
        clauses.append('o.created_at >= ?'); values.append(start+'T00:00:00+00:00')
    if end:
        end_date=date.fromisoformat(end)
        clauses.append('o.created_at < ?'); values.append((end_date+timedelta(days=1)).isoformat()+'T00:00:00+00:00')
    if start and end and start>end: raise ValueError('Start date must not follow end date')
    if status:
        if status not in ('pending','capture_in_progress','payment_uncertain','paid','shipped','cancelled','refunded'): raise ValueError('Invalid status')
        if status=='shipped': clauses.append('f.order_id IS NOT NULL')
        elif status=='paid': clauses.append("o.status='paid' AND f.order_id IS NULL")
        else: clauses.append('o.status=?'); values.append(status)
    if sku:
        if len(sku)>64: raise ValueError('Invalid SKU')
        clauses.append('EXISTS (SELECT 1 FROM order_items i WHERE i.order_id=o.id AND i.sku=?)'); values.append(sku)
    if jurisdiction:
        if len(jurisdiction)>100: raise ValueError('Invalid jurisdiction')
        clauses.append("json_extract(q.quote_json,'$.jurisdiction')=?"); values.append(jurisdiction)
    query='''SELECT o.id,o.created_at,CASE WHEN f.order_id IS NOT NULL THEN 'shipped' ELSE o.status END AS display_status,
        o.subtotal_cents,o.shipping_cents,o.tax_cents,o.total_cents,q.quote_json,p.capture_id
        FROM orders o LEFT JOIN fulfillment f ON f.order_id=o.id LEFT JOIN tax_quotes q ON q.order_id=o.id
        LEFT JOIN payments p ON p.order_id=o.id'''
    if clauses: query+=' WHERE '+' AND '.join(clauses)
    query+=' ORDER BY o.created_at DESC,o.id DESC'
    with closing(connect(path)) as db:
        for row in db.execute(query,values): yield dict(row)


US_STATES = set('AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.split())


def record_external_sale(path, source, external_ref, state, merchandise_cents, transaction_count, sale_date, cookbook_campaign=False, paperback_units=0, hardcover_units=0):
    state = state.strip().upper()
    source = source.strip()
    external_ref = external_ref.strip()
    parsed_date = date.fromisoformat(sale_date)
    if (state not in US_STATES or source not in ('signed_book','other_direct','cookbook_external')
            or not external_ref or len(external_ref) > 100
            or type(merchandise_cents) is not int or not 0 <= merchandise_cents <= 1000000000
            or type(transaction_count) is not int or not 1 <= transaction_count <= 1000000
            or parsed_date > date.today() or type(cookbook_campaign) is not bool
            or cookbook_campaign != (source == 'cookbook_external')
            or type(paperback_units) is not int or type(hardcover_units) is not int
            or not 0 <= paperback_units <= 100 or not 0 <= hardcover_units <= 25
            or (cookbook_campaign and not paperback_units + hardcover_units)
            or (not cookbook_campaign and (paperback_units or hardcover_units))):
        raise ValueError('Invalid external sales record')
    with closing(connect(path)) as db:
        db.execute('INSERT INTO external_sales(source,external_ref,state,merchandise_cents,transaction_count,cookbook_campaign,paperback_units,hardcover_units,sale_date,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
                   (source,external_ref,state,merchandise_cents,transaction_count,int(cookbook_campaign),paperback_units,hardcover_units,parsed_date.isoformat(),datetime.now(timezone.utc).isoformat()))


def state_sales_report(path):
    with closing(connect(path)) as db:
        rows = db.execute("""SELECT state,SUM(merchandise_cents) merchandise_cents,SUM(transactions) transactions FROM (
            SELECT upper(json_extract(c.address_json,'$.state')) state,o.subtotal_cents merchandise_cents,1 transactions
            FROM orders o JOIN customers c ON c.id=o.customer_id
            WHERE o.status IN ('paid','refunded','capture_in_progress','payment_uncertain')
            UNION ALL
            SELECT state,merchandise_cents,transaction_count FROM external_sales
        ) GROUP BY state ORDER BY state""").fetchall()
        return [dict(row) for row in rows]


def record_jurisdiction_review(path, state, policy, evidence):
    state = state.strip().upper()
    evidence = evidence.strip()
    if (state not in US_STATES or policy not in ('hold','collect_florida','no_collection')
            or (policy == 'collect_florida' and state != 'FL')
            or (policy == 'no_collection' and state == 'FL')
            or not evidence or len(evidence) > 2000):
        raise ValueError('Invalid jurisdiction review')
    now = datetime.now(timezone.utc).isoformat()
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('INSERT INTO jurisdiction_review_history(state,policy,evidence,reviewed_at) VALUES (?,?,?,?)', (state,policy,evidence,now))
            db.execute('INSERT INTO jurisdiction_reviews(state,policy,evidence,reviewed_at) VALUES (?,?,?,?) ON CONFLICT(state) DO UPDATE SET policy=excluded.policy,evidence=excluded.evidence,reviewed_at=excluded.reviewed_at', (state,policy,evidence,now))
            db.commit()
        except BaseException:
            db.rollback(); raise


def jurisdiction_reviews(path):
    with closing(connect(path)) as db:
        return [dict(row) for row in db.execute('SELECT * FROM jurisdiction_reviews ORDER BY state')]
