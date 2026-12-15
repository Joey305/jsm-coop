"""Isolated SQLite inventory foundation for the RANDY sandbox service.

Not connected to checkout. Use a dedicated file on persistent local storage;
never put the database on a network filesystem or use the analytics database.
"""
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path

PRICES = {'paperback': 3299, 'hardcover': 4499}
ACTIVE = ('reserved', 'checkout_ready', 'payment_uncertain', 'paid', 'shipped')


class InventoryError(Exception):
    pass


def connect(path):
    if not path or str(path) == ':memory:':
        raise ValueError('A persistent, dedicated database path is required')
    db = sqlite3.connect(str(path), timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA busy_timeout=10000')
    return db


def initialize(path):
    path = Path(path)
    if not path.is_absolute() or path.name == 'jsm_analytics.sqlite3':
        raise ValueError('Use an absolute, separate cookbook database path')
    with closing(connect(path)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('''CREATE TABLE IF NOT EXISTS cookbook_inventory (
                sku TEXT PRIMARY KEY CHECK (sku IN ('paperback','hardcover')),
                preorder_limit INTEGER NOT NULL CHECK (preorder_limit >= 0),
                on_hand INTEGER NOT NULL DEFAULT 0 CHECK (on_hand >= 0))''')
            db.execute('''CREATE TABLE IF NOT EXISTS cookbook_reservations (
                id TEXT PRIMARY KEY, status TEXT NOT NULL CHECK
                    (status IN ('reserved','checkout_ready','payment_uncertain','paid','shipped','cancelled')),
                paperback INTEGER NOT NULL CHECK (paperback >= 0),
                hardcover INTEGER NOT NULL CHECK (hardcover >= 0),
                subtotal_cents INTEGER NOT NULL, shipping_cents INTEGER NOT NULL,
                total_cents INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                CHECK (paperback + hardcover > 0))''')
            db.executemany('INSERT OR IGNORE INTO cookbook_inventory(sku,preorder_limit) VALUES (?,?)',
                           [('paperback',100),('hardcover',25)])
            db.commit()
        except BaseException:
            db.rollback()
            raise


def reserve(path, paperback, hardcover):
    if any(type(q) is not int or q < 0 or q > 100 for q in (paperback, hardcover)) or paperback + hardcover == 0:
        raise ValueError('Select valid book quantities')
    subtotal = paperback * PRICES['paperback'] + hardcover * PRICES['hardcover']
    shipping = 0 if subtotal >= 8000 else 795
    order_id = str(uuid.uuid4())
    with closing(connect(path)) as db:
        # The write lock covers both the availability check and the insert.
        db.execute('BEGIN IMMEDIATE')
        try:
            limits = {row['sku']: row['preorder_limit'] for row in db.execute('SELECT sku,preorder_limit FROM cookbook_inventory')}
            if set(limits) != set(PRICES):
                raise RuntimeError('Inventory is not initialized')
            placeholders = ','.join('?' for _ in ACTIVE)
            used = db.execute(f'SELECT COALESCE(SUM(paperback),0) AS paperback, COALESCE(SUM(hardcover),0) AS hardcover FROM cookbook_reservations WHERE status IN ({placeholders})', ACTIVE).fetchone()
            for sku, quantity in (('paperback',paperback), ('hardcover',hardcover)):
                if quantity > limits[sku] - used[sku]:
                    raise InventoryError(f'Not enough {sku} preorder spots remain')
            db.execute('INSERT INTO cookbook_reservations(id,status,paperback,hardcover,subtotal_cents,shipping_cents,total_cents) VALUES (?,\'reserved\',?,?,?,?,?)',
                       (order_id,paperback,hardcover,subtotal,shipping,subtotal+shipping))
            db.commit()
            return {'id': order_id, 'subtotal_cents': subtotal, 'shipping_cents': shipping, 'total_cents': subtotal + shipping}
        except BaseException:
            db.rollback()
            raise
