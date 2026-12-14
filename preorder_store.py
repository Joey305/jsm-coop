"""Durable storage for cookbook preorder allocations and payment states.

All allocation changes lock the inventory rows in a consistent order. Pending
and uncertain payments retain allocations until an operator reconciles them.
"""
import json
import uuid

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

SKUS = ('paperback', 'hardcover')
PRICES = {'paperback': 3299, 'hardcover': 4499}
ACTIVE_STATUSES = ('reserved', 'checkout_ready', 'payment_uncertain', 'paid', 'shipped')

SCHEMA = '''
CREATE TABLE IF NOT EXISTS cookbook_inventory (
  sku TEXT PRIMARY KEY CHECK (sku IN ('paperback', 'hardcover')),
  preorder_limit INTEGER NOT NULL CHECK (preorder_limit >= 0),
  on_hand INTEGER NOT NULL DEFAULT 0 CHECK (on_hand >= 0)
);
ALTER TABLE cookbook_inventory ADD COLUMN IF NOT EXISTS on_hand INTEGER NOT NULL DEFAULT 0 CHECK (on_hand >= 0);
CREATE TABLE IF NOT EXISTS cookbook_preorders (
  id UUID PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('reserved','checkout_ready','payment_uncertain','paid','shipped','cancelled')),
  paperback INTEGER NOT NULL CHECK (paperback >= 0),
  hardcover INTEGER NOT NULL CHECK (hardcover >= 0),
  paperback_unit_cents INTEGER NOT NULL,
  hardcover_unit_cents INTEGER NOT NULL,
  subtotal_cents INTEGER NOT NULL,
  shipping_cents INTEGER NOT NULL,
  total_cents INTEGER NOT NULL,
  country TEXT NOT NULL CHECK (country IN ('US','CA')),
  shipping_window TEXT NOT NULL,
  paypal_order_id TEXT UNIQUE,
  capture_id TEXT UNIQUE,
  buyer JSONB,
  approved_shipping JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  paid_at TIMESTAMPTZ,
  shipped_at TIMESTAMPTZ,
  tracking_number TEXT NOT NULL DEFAULT '',
  CHECK (paperback + hardcover > 0)
);
ALTER TABLE cookbook_preorders ADD COLUMN IF NOT EXISTS approved_shipping JSONB;
-- Earlier sandbox orders used these unit prices. Preserve those snapshots
-- when upgrading rather than rewriting existing orders with current prices.
ALTER TABLE cookbook_preorders ADD COLUMN IF NOT EXISTS paperback_unit_cents INTEGER NOT NULL DEFAULT 3200;
ALTER TABLE cookbook_preorders ADD COLUMN IF NOT EXISTS hardcover_unit_cents INTEGER NOT NULL DEFAULT 4200;
CREATE INDEX IF NOT EXISTS cookbook_preorders_status_idx ON cookbook_preorders(status);
'''

class InventoryError(Exception):
    pass


def connect(url):
    if not url or not url.startswith(('postgres://', 'postgresql://')):
        raise RuntimeError('A PostgreSQL preorder database is required')
    return psycopg.connect(url, row_factory=dict_row, connect_timeout=8)


def initialize(url):
    with connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA)
            cur.execute("INSERT INTO cookbook_inventory(sku, preorder_limit) VALUES ('paperback',100),('hardcover',25) ON CONFLICT DO NOTHING")


def totals(paperback, hardcover, country, us_shipping, ca_shipping, ca_additional=0):
    # bool is a subclass of int, so reject it explicitly as untrusted input.
    if any(type(n) is not int or n < 0 or n > 100 for n in (paperback, hardcover)) or paperback + hardcover < 1:
        raise ValueError('Choose at least one book; quantities must be whole numbers.')
    if country not in ('US', 'CA'):
        raise ValueError('Choose United States or Canada.')
    rates = (us_shipping,) if country == 'US' else (ca_shipping, ca_additional)
    if any(type(n) is not int or n < 0 for n in rates):
        raise ValueError('Shipping rates are not configured.')
    subtotal = paperback * PRICES['paperback'] + hardcover * PRICES['hardcover']
    shipping = (0 if subtotal >= 7500 else us_shipping) if country == 'US' else ca_shipping + (paperback + hardcover - 1) * ca_additional
    return subtotal, shipping, subtotal + shipping


def create_reservation(url, paperback, hardcover, country, us_shipping, ca_shipping, shipping_window, ca_additional=0):
    subtotal, shipping, total = totals(paperback, hardcover, country, us_shipping, ca_shipping, ca_additional)
    if not shipping_window.strip():
        raise ValueError('Shipping window is not configured.')
    order_id = uuid.uuid4()
    with connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT sku, preorder_limit FROM cookbook_inventory ORDER BY sku FOR UPDATE')
            limits = {r['sku']: r['preorder_limit'] for r in cur.fetchall()}
            if set(limits) != set(SKUS):
                raise RuntimeError('Inventory has not been initialized')
            cur.execute('SELECT COALESCE(SUM(paperback),0) AS paperback, COALESCE(SUM(hardcover),0) AS hardcover FROM cookbook_preorders WHERE status = ANY(%s)', (list(ACTIVE_STATUSES),))
            used = cur.fetchone()
            for sku, quantity in [('paperback',paperback),('hardcover',hardcover)]:
                if quantity > limits[sku] - used[sku]:
                    raise InventoryError(f'Not enough {sku} preorder spots remain.')
            cur.execute('''INSERT INTO cookbook_preorders(id,status,paperback,hardcover,paperback_unit_cents,hardcover_unit_cents,subtotal_cents,shipping_cents,total_cents,country,shipping_window)
                           VALUES (%s,'reserved',%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
                        (order_id,paperback,hardcover,PRICES['paperback'],PRICES['hardcover'],subtotal,shipping,total,country,shipping_window.strip()))
            return cur.fetchone()


def set_checkout(url, order_id, paypal_id):
    with connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE cookbook_preorders SET status='checkout_ready', paypal_order_id=%s WHERE id=%s AND status='reserved' RETURNING id", (paypal_id, order_id))
            if not cur.fetchone():
                raise RuntimeError('Reservation no longer available')


def cancel_unissued(url, order_id):
    # Only used before an approval link has been delivered to a buyer.
    with connect(url) as conn:
        conn.execute("UPDATE cookbook_preorders SET status='cancelled' WHERE id=%s AND status='reserved' AND paypal_order_id IS NULL", (order_id,))


def inventory(url):
    with connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT sku,preorder_limit,on_hand FROM cookbook_inventory ORDER BY sku')
            records = {r['sku']: r for r in cur.fetchall()}
            limits = {sku: row['preorder_limit'] for sku, row in records.items()}
            cur.execute('SELECT COALESCE(SUM(paperback),0) AS paperback, COALESCE(SUM(hardcover),0) AS hardcover FROM cookbook_preorders WHERE status = ANY(%s)', (list(ACTIVE_STATUSES),))
            used = cur.fetchone()
            return {sku:{'limit':limits.get(sku,0),'reserved':int(used[sku]),'remaining':max(0,limits.get(sku,0)-used[sku]),'on_hand':records.get(sku,{}).get('on_hand',0)} for sku in SKUS}


def set_limits(url, paperback, hardcover, paperback_on_hand, hardcover_on_hand):
    if any(type(x) is not int or x < 0 for x in (paperback,hardcover,paperback_on_hand,hardcover_on_hand)):
        raise ValueError('Preorder limits must be non-negative whole numbers.')
    with connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute('SELECT sku FROM cookbook_inventory ORDER BY sku FOR UPDATE')
            if len(cur.fetchall()) != 2:
                raise RuntimeError('Inventory has not been initialized')
            cur.execute('SELECT COALESCE(SUM(paperback),0) AS paperback,COALESCE(SUM(hardcover),0) AS hardcover FROM cookbook_preorders WHERE status = ANY(%s)',(list(ACTIVE_STATUSES),))
            used=cur.fetchone()
            if paperback < used['paperback'] or hardcover < used['hardcover']:
                raise InventoryError('A limit cannot be lower than the number already reserved.')
            for sku,limit,on_hand in [('paperback',paperback,paperback_on_hand),('hardcover',hardcover,hardcover_on_hand)]:
                cur.execute('UPDATE cookbook_inventory SET preorder_limit=%s,on_hand=%s WHERE sku=%s',(limit,on_hand,sku))


def orders(url):
    with connect(url) as conn:
        return conn.execute('SELECT * FROM cookbook_preorders ORDER BY created_at DESC LIMIT 500').fetchall()


def mark_shipped(url, order_id, tracking):
    tracking=tracking.strip()
    if len(tracking)>100:
        raise ValueError('Tracking number is too long.')
    with connect(url) as conn:
        with conn.cursor() as cur:
            # Lock inventory first, consistently with reservation and limit changes.
            cur.execute('SELECT sku,on_hand FROM cookbook_inventory ORDER BY sku FOR UPDATE')
            stock={row['sku']: row['on_hand'] for row in cur.fetchall()}
            order=cur.execute("SELECT * FROM cookbook_preorders WHERE id=%s FOR UPDATE",(order_id,)).fetchone()
            if not order or order['status']!='paid':
                raise ValueError('Only paid orders can be marked shipped.')
            if any(order[sku] > stock.get(sku,0) for sku in SKUS):
                raise InventoryError('Not enough physical copies on hand to ship this order.')
            for sku in SKUS:
                cur.execute('UPDATE cookbook_inventory SET on_hand=on_hand-%s WHERE sku=%s',(order[sku],sku))
            cur.execute("UPDATE cookbook_preorders SET status='shipped',shipped_at=now(),tracking_number=%s WHERE id=%s",(tracking,order_id))
