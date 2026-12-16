"""SMTP delivery for the existing commerce notification outbox.

A disconnect after SMTP DATA may mean the provider accepted the message. Such
attempts require operator review, rather than an unsafe automatic resend.
"""
import html
import os
import re
import smtplib
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr

import preorder_store as store
from deploy.randy_jsmcoop.cookbook_inventory import connect


def config():
    mode = os.getenv('COOKBOOK_PREORDER_MODE', '').strip()
    recipient_key = 'COMMERCE_SANDBOX_INBOX' if mode == 'sandbox' else 'COMMERCE_ADMIN_INBOX'
    keys = ('JSM_COMMERCE_DB_PATH', 'COMMERCE_SMTP_HOST', 'COMMERCE_SMTP_PORT',
            'COMMERCE_SMTP_USERNAME', 'COMMERCE_SMTP_PASSWORD', 'COMMERCE_MAIL_FROM',
            'COMMERCE_MAIL_REPLY_TO', recipient_key)
    values = {k: os.getenv(k, '').strip() for k in keys}
    if mode not in ('sandbox', 'production') or not all(values.values()):
        raise ValueError('Email configuration is incomplete')
    if mode == 'production' and os.getenv('COMMERCE_PRODUCTION_EMAIL_ENABLED') != '1':
        raise ValueError('Production email is disabled')
    values['MODE'] = mode
    for key in ('COMMERCE_MAIL_FROM', 'COMMERCE_MAIL_REPLY_TO', recipient_key):
        if not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+', values[key]):
            raise ValueError('Invalid email address in configuration')
    values['COMMERCE_SMTP_PORT'] = int(values['COMMERCE_SMTP_PORT'])
    return values


def render(order, kind, cfg, notification_id):
    if kind in ('order_confirmation', 'admin_order_confirmation') and not order.get('capture_id'):
        raise ValueError('A verified capture is required')
    preorder = any(i['purchase_type'] == 'preorder' for i in order['items'])
    titles = {'order_confirmation': 'Preorder confirmed' if preorder else 'Order confirmed',
              'admin_order_confirmation': 'New paid order', 'shipment_confirmation': 'Your order has shipped',
              'refund_confirmation': 'Your refund is confirmed', 'partial_refund': 'Your refund is confirmed', 'cancellation_confirmation': 'Your order is cancelled',
              'shipping_delay': 'An update on your shipping window'}
    template_kind = 'shipping_delay' if kind.startswith('shipping_delay:') else 'partial_refund' if kind.startswith('partial_refund:') else kind
    title = titles[template_kind]
    money = lambda n: '${:,.2f}'.format((n or 0) / 100)
    items = [f"{i['quantity']} × {i['product_name']} — {i['variant_name']} ({i['purchase_type']}) · {money(i['unit_cents'])} each · ships {i['fulfillment_commitment']}" for i in order['items']]
    address = order.get('approved_shipping') or order['address']
    # Provider shipping fields and checkout address fields use different names.
    if isinstance(address.get('address'), dict): address = address['address']
    required = ('address_line_1', 'admin_area_2', 'admin_area_1', 'postal_code', 'country_code') if 'address_line_1' in address else ('line1', 'city', 'state', 'postal_code', 'country')
    if any(not isinstance(address.get(k), str) or not address[k].strip() for k in required):
        raise ValueError('Shipping address is incomplete; review the order before sending')
    address_parts = [address.get(k, '') for k in ('address_line_1','address_line_2','admin_area_2','admin_area_1','postal_code','country_code')] if 'address_line_1' in address else [address.get(k, '') for k in ('line1','line2','city','state','postal_code','country')]
    sandbox = cfg.get('MODE', 'sandbox') == 'sandbox'
    lines = [f"Hello {order['name']},", title + '.', f"Order reference: {order['id']}"] + items
    if order.get('capture_id'):
        lines += [f"Merchandise: {money(order['subtotal_cents'])}", f"Shipping: {money(order['shipping_cents'])}", f"Sales tax: {money(order['tax_cents'])}", f"Total paid: {money(order['total_cents'])}", 'Payment: verified and captured' + (' (sandbox).' if sandbox else '.')]
    lines += ['Shipping address: ' + ', '.join(str(x) for x in address_parts if x)]
    if kind == 'shipment_confirmation':
        lines += ['Carrier: ' + (order.get('carrier') or 'Not provided'), 'Tracking: ' + (order.get('tracking_number') or 'Not provided')]
    if template_kind == 'shipping_delay': lines += [order['notification_message']]
    if template_kind == 'partial_refund':
        refund = order['refund_adjustment']
        lines += [f"Refund amount: {money(refund['amount_cents'])}", f"Refund breakdown: merchandise {money(refund['merchandise_cents'])}; shipping {money(refund['shipping_cents'])}; tax {money(refund['tax_cents'])}."]
    lines += [f"Questions? Contact {cfg['COMMERCE_MAIL_REPLY_TO']}"]
    if sandbox: lines.append('SANDBOX TEST — no real payment or fulfillment.')
    msg = EmailMessage()
    msg['Subject'] = ('[SANDBOX TEST] ' if sandbox else '') + title
    msg['From'] = formataddr(('JSM Cooperative', cfg['COMMERCE_MAIL_FROM']))
    recipient = cfg['COMMERCE_SANDBOX_INBOX'] if sandbox else (cfg['COMMERCE_ADMIN_INBOX'] if kind == 'admin_order_confirmation' else order['email'])
    if not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+', recipient):
        raise ValueError('Invalid notification recipient')
    msg['To'] = recipient
    msg['Reply-To'] = cfg['COMMERCE_MAIL_REPLY_TO']
    msg['Message-ID'] = f"<commerce-{notification_id}@jsmcoop.com>"
    msg.set_content('\n'.join(lines))
    body = ''.join('<p style="margin:12px 0">' + html.escape(line) + '</p>' for line in lines)
    msg.add_alternative('<!doctype html><html><body style="margin:0;background:#f5f1eb;font-family:Arial,sans-serif;color:#202f2a"><div style="max-width:600px;margin:auto;background:white"><div style="background:#173e35;color:white;padding:24px;font-size:22px;font-weight:bold"><img src="https://jsmcoop.com/static/images/logo-nav.webp" alt="JSM Cooperative" width="120" style="max-width:100%;height:auto"> JSM Cooperative</div><div style="padding:28px"><h1 style="font-size:25px">' + html.escape(title) + '</h1><img src="https://jsmcoop.com/static/images/cookbooks/diabetic-diets-cover.jpg" alt="Diabetic Diets 2027 cookbook" width="120" style="max-width:100%;height:auto">' + body + '</div></div></body></html>', subtype='html')
    return msg


def migrate(path, mode='sandbox'):
    if not os.path.isfile(path):
        raise ValueError('Notification database does not exist')
    with closing(connect(path)) as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='deployment_identity'").fetchone()
        marker = db.execute('SELECT environment FROM deployment_identity').fetchone() if exists else None
        is_production = bool(marker and marker['environment'] == 'production')
        if (mode == 'production') != is_production:
            raise ValueError('Notification database does not match the deployment environment')
    store.initialize(path)
    with closing(connect(path)) as db:
        cols = {r['name'] for r in db.execute('PRAGMA table_info(notifications)')}
        for col in ('last_error', 'next_attempt_at', 'sent_at'):
            if col not in cols: db.execute('ALTER TABLE notifications ADD COLUMN ' + col + ' TEXT')
        # A process interrupted during SMTP delivery cannot safely be retried automatically.
        db.execute("UPDATE notifications SET status='uncertain',last_error='Interrupted during delivery; check provider before retry' WHERE status='sending'")
        db.execute("""INSERT OR IGNORE INTO notifications(order_id,kind,created_at)
                   SELECT o.id,'admin_order_confirmation',? FROM orders o JOIN payments p ON p.order_id=o.id
                   WHERE p.capture_id IS NOT NULL AND o.status IN ('paid','refunded')""", (datetime.now(timezone.utc).isoformat(),))


def process_one(cfg):
    path = cfg['JSM_COMMERCE_DB_PATH']
    with closing(connect(path)) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("SELECT * FROM notifications WHERE status IN ('pending','retry') AND (next_attempt_at IS NULL OR next_attempt_at<=?) ORDER BY id LIMIT 1", (datetime.now(timezone.utc).isoformat(),)).fetchone()
        if not row:
            db.commit(); return False
        db.execute("UPDATE notifications SET status='sending',attempts=attempts+1,last_error=NULL WHERE id=?", (row['id'],))
        db.commit()
    started_data = False
    try:
        order = store.get_order(path, row['order_id'])
        if row['kind'] == 'shipping_delay' or row['kind'].startswith('shipping_delay:'):
            with closing(connect(path)) as db:
                details = db.execute('SELECT message FROM notification_details WHERE order_id=? AND kind=?', (row['order_id'], row['kind'])).fetchone()
            if not details: raise ValueError('Shipping delay details are missing')
            order['notification_message'] = details['message']
        if row['kind'].startswith('partial_refund:'):
            refund = store.partial_refund(path, row['kind'].split(':', 1)[1])
            if not refund or refund['status'] != 'completed': raise ValueError('Refund details are unavailable')
            order['refund_adjustment'] = refund
        message = render(order, row['kind'], cfg, row['id'])
        with smtplib.SMTP(cfg['COMMERCE_SMTP_HOST'], cfg['COMMERCE_SMTP_PORT'], timeout=30) as smtp:
            smtp.ehlo(); smtp.starttls(); smtp.ehlo()
            smtp.login(cfg['COMMERCE_SMTP_USERNAME'], cfg['COMMERCE_SMTP_PASSWORD'])
            started_data = True
            smtp.send_message(message)
    except Exception as exc:
        # Explicit SMTP rejection is known not to have delivered. A disconnect
        # during send is ambiguous and must not trigger automatic duplication.
        rejected = isinstance(exc, (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError))
        status = 'retry' if not started_data or rejected else 'uncertain'
        from datetime import timedelta
        next_time = (datetime.now(timezone.utc) + timedelta(minutes=min(60, 2 ** min(row['attempts'], 6)))).isoformat()
        with closing(connect(path)) as db:
            db.execute('UPDATE notifications SET status=?,last_error=?,next_attempt_at=? WHERE id=? AND status=\'sending\'', (status, type(exc).__name__, next_time, row['id']))
        return True
    with closing(connect(path)) as db:
        db.execute("UPDATE notifications SET status='sent',sent_at=? WHERE id=? AND status='sending'", (datetime.now(timezone.utc).isoformat(), row['id']))
    return True


def main():
    cfg = config()
    migrate(cfg['JSM_COMMERCE_DB_PATH'], cfg['MODE'])
    while True:
        if not process_one(cfg): time.sleep(15)

if __name__ == '__main__': main()
