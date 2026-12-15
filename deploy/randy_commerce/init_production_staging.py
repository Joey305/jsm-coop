"""Initialize an empty, isolated production staging database. No live payments."""
import os
import sys
from pathlib import Path

import preorder_store
from deploy.randy_jsmcoop.cookbook_inventory import connect
from contextlib import closing


def initialize(base):
    base = Path(base).expanduser().resolve()
    if base.exists():
        raise FileExistsError('Refusing to overwrite an existing production directory')
    base.mkdir(mode=0o700)
    for name in ('app', 'config', 'data', 'backups'):
        (base / name).mkdir(mode=0o700)
    database = base / 'data' / 'commerce.sqlite3'
    old = os.umask(0o077)
    try:
        preorder_store.initialize(str(database))
        with closing(connect(str(database))) as db:
            db.execute("CREATE TABLE deployment_identity (environment TEXT PRIMARY KEY CHECK(environment='production'))")
            db.execute("INSERT INTO deployment_identity VALUES ('production')")
            db.execute("UPDATE products SET name=? WHERE id='cookbook'", ('MemoVela Cookbooks: Diabetic Diets — 2027 Edition',))
            db.execute("UPDATE commerce_settings SET value=8000 WHERE key='free_shipping_threshold_cents'")
            db.execute("UPDATE commerce_settings SET value=795 WHERE key='shipping_cents'")
            if db.execute('SELECT count(*) FROM orders').fetchone()[0] != 0:
                raise RuntimeError('Production database is not empty')
        os.chmod(database, 0o600)
        config = base / 'config' / 'production.env'
        config.write_text('COOKBOOK_PREORDER_MODE=disabled\nJSM_COMMERCE_DB_PATH=' + str(database) + '\n', encoding='utf-8')
        os.chmod(config, 0o600)
    finally:
        os.umask(old)


if __name__ == '__main__':
    if len(sys.argv) != 2: raise SystemExit('Usage: init_production_staging.py /absolute/new/directory')
    initialize(sys.argv[1])
