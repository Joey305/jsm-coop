"""Periodically check known pending refunds without submitting payments or refunds."""
import sqlite3
from contextlib import closing

from app import app
import cookbook_preorders as checkout


def main():
    with app.app_context():
        cfg = checkout.settings()
        if not checkout.provider_ready(cfg):
            raise RuntimeError('PayPal reconciliation is not configured')
        with closing(sqlite3.connect(cfg['database'])) as db:
            ids = [row[0] for row in db.execute("SELECT order_id FROM refunds WHERE status IN ('pending','uncertain') AND provider_refund_id IS NOT NULL ORDER BY created_at LIMIT 20")]
        failures = 0
        for order_id in ids:
            try:
                checkout.reconcile_full_refund(cfg, order_id)
            except Exception as exc:
                failures += 1
                app.logger.warning('Refund status check needs review: %s', type(exc).__name__)
        if failures:
            raise RuntimeError('Some refund status checks need review')


if __name__ == '__main__':
    main()
