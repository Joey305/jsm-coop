"""Isolated SQLite commerce store. No payment processing is enabled here."""
import json
import hashlib
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .cookbook_inventory import connect


class Conflict(ValueError):
    pass


def initialize(path):
    path = Path(path)
    if not path.is_absolute() or path.name == 'jsm_analytics.sqlite3':
        raise ValueError('Use an absolute, separate commerce database path')
    with closing(connect(path)) as db:
        db.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS products (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS variants (
            sku TEXT PRIMARY KEY, product_id TEXT NOT NULL REFERENCES products(id),
            name TEXT NOT NULL, price_cents INTEGER NOT NULL CHECK(price_cents >= 0),
            capacity INTEGER NOT NULL CHECK(capacity >= 0),
            purchase_type TEXT NOT NULL CHECK(purchase_type IN ('preorder','retail')),
            fulfillment_commitment TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS customers (
            id TEXT PRIMARY KEY, email TEXT NOT NULL, name TEXT NOT NULL, address_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id),
            status TEXT NOT NULL CHECK(status IN ('pending','capture_in_progress','payment_uncertain','paid','cancelled','refunded')),
            subtotal_cents INTEGER NOT NULL, shipping_cents INTEGER NOT NULL,
            tax_cents INTEGER, total_cents INTEGER, created_at TEXT NOT NULL, expires_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS order_items (
            order_id TEXT NOT NULL REFERENCES orders(id), sku TEXT NOT NULL REFERENCES variants(sku),
            product_name TEXT NOT NULL, variant_name TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity > 0),
            unit_cents INTEGER NOT NULL, purchase_type TEXT NOT NULL, fulfillment_commitment TEXT NOT NULL,
            PRIMARY KEY(order_id,sku));
        CREATE TABLE IF NOT EXISTS commerce_settings (
            key TEXT PRIMARY KEY, value INTEGER NOT NULL CHECK(value >= 0));
        INSERT OR IGNORE INTO commerce_settings VALUES ('shipping_cents',795),('free_shipping_threshold_cents',7500);
        CREATE TABLE IF NOT EXISTS reservation_requests (
            request_key TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, response_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS physical_stock (
            sku TEXT PRIMARY KEY REFERENCES variants(sku), on_hand INTEGER NOT NULL DEFAULT 0 CHECK(on_hand >= 0));
        CREATE TABLE IF NOT EXISTS fulfillment (
            order_id TEXT PRIMARY KEY REFERENCES orders(id), shipped_at TEXT, tracking_number TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS order_status_idx ON orders(status,expires_at);
        ''')
        db.execute("INSERT OR IGNORE INTO products(id,name) VALUES ('cookbook','Diabetic Diets 2027')")
        db.executemany('''INSERT OR IGNORE INTO variants(sku,product_id,name,price_cents,capacity,purchase_type,fulfillment_commitment)
                          VALUES (?,?,?,?,?,?,?)''', [
            ('paperback','cookbook','Paperback',3299,100,'preorder','January 19–31, 2027'),
            ('hardcover','cookbook','Hardcover',4499,25,'preorder','January 19–31, 2027')])


def catalog(path):
    with closing(connect(path)) as db:
        return [dict(row) for row in db.execute('''SELECT v.*,p.name AS product_name FROM variants v
            JOIN products p ON p.id=v.product_id WHERE v.active=1 AND p.active=1 ORDER BY v.sku''')]


def reserve(path, items, customer, now=None, *, idempotency_key=None):
    if not isinstance(items, dict) or not items or len(items) > 50:
        raise ValueError('Select at least one product')
    if any(not isinstance(sku, str) or type(q) is not int or not 1 <= q <= 100 for sku, q in items.items()):
        raise ValueError('Invalid quantity')
    if not isinstance(customer, dict) or not all(isinstance(customer.get(k), str) and customer[k].strip() and len(customer[k]) <= 200 for k in ('name','email')):
        raise ValueError('Customer name and email are required')
    address = customer.get('address')
    if not isinstance(address, dict) or not all(isinstance(address.get(k), str) and address[k].strip() and len(address[k]) <= 200 for k in ('line1','city','state','postal_code','country')) or address['country'].upper() != 'US':
        raise ValueError('A complete US shipping address is required')
    if idempotency_key is not None and (not isinstance(idempotency_key,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',idempotency_key)):
        raise ValueError('Invalid idempotency key')
    payload_hash=hashlib.sha256(json.dumps({'items':items,'customer':customer},sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest() if idempotency_key else None
    now = now or datetime.now(timezone.utc)
    created = now.isoformat()
    expires = (now + timedelta(minutes=30)).isoformat()
    order_id, customer_id = str(uuid.uuid4()), str(uuid.uuid4())
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            if idempotency_key:
                prior=db.execute('SELECT payload_hash,response_json FROM reservation_requests WHERE request_key=?',(idempotency_key,)).fetchone()
                if prior:
                    if prior['payload_hash'] != payload_hash: raise Conflict('Idempotency key already used for a different request')
                    result=json.loads(prior['response_json'])
                    db.commit()
                    return result
            # Only untouched pending orders may expire. Uncertain captures always retain inventory.
            db.execute("UPDATE orders SET status='cancelled' WHERE status='pending' AND expires_at <= ?", (created,))
            rows = []
            for sku, quantity in items.items():
                row = db.execute('''SELECT v.*,p.name AS product_name FROM variants v JOIN products p ON p.id=v.product_id
                    WHERE v.sku=? AND v.active=1 AND p.active=1''', (sku,)).fetchone()
                if not row:
                    raise ValueError('Unknown or unavailable product')
                used = db.execute('''SELECT COALESCE(SUM(i.quantity),0) FROM order_items i JOIN orders o ON o.id=i.order_id
                    WHERE i.sku=? AND o.status IN ('pending','capture_in_progress','payment_uncertain','paid','refunded')''', (sku,)).fetchone()[0]
                if quantity > row['capacity'] - used:
                    raise Conflict('Insufficient inventory')
                if row['purchase_type'] == 'retail':
                    stock=db.execute('SELECT on_hand FROM physical_stock WHERE sku=?',(sku,)).fetchone()
                    unshipped=db.execute("SELECT COALESCE(SUM(i.quantity),0) FROM order_items i JOIN orders o ON o.id=i.order_id LEFT JOIN fulfillment f ON f.order_id=o.id WHERE i.sku=? AND o.status IN ('pending','capture_in_progress','payment_uncertain','paid','refunded') AND f.order_id IS NULL", (sku,)).fetchone()[0]
                    if not stock or quantity > stock['on_hand'] - unshipped:
                        raise Conflict('Insufficient physical inventory')
                rows.append((row, quantity))
            subtotal = sum(row['price_cents'] * q for row, q in rows)
            settings={r['key']:r['value'] for r in db.execute('SELECT key,value FROM commerce_settings')}
            shipping = 0 if subtotal >= settings['free_shipping_threshold_cents'] else settings['shipping_cents']
            db.execute('INSERT INTO customers VALUES (?,?,?,?)', (customer_id, customer['email'].strip(), customer['name'].strip(), json.dumps(address)))
            db.execute('INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?)', (order_id, customer_id, 'pending', subtotal, shipping, None, None, created, expires))
            for row, q in rows:
                db.execute('INSERT INTO order_items VALUES (?,?,?,?,?,?,?,?)', (order_id, row['sku'], row['product_name'], row['name'], q, row['price_cents'], row['purchase_type'], row['fulfillment_commitment']))
            result={'id': order_id, 'status': 'pending', 'subtotal_cents': subtotal, 'shipping_cents': shipping, 'tax_cents': None, 'total_cents': None, 'expires_at': expires}
            if idempotency_key:
                db.execute('INSERT INTO reservation_requests VALUES (?,?,?)',(idempotency_key,payload_hash,json.dumps(result)))
            db.commit()
            return result
        except BaseException:
            db.rollback()
            raise
