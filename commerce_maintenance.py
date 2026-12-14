"""Local maintenance tasks for the sandbox commerce SQLite database."""
import argparse
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def expire_pending(path):
    from deploy.randy_jsmcoop.cookbook_inventory import connect
    with closing(connect(path)) as db:
        return db.execute("UPDATE orders SET status='cancelled' WHERE status='pending' AND expires_at <= ?",(datetime.now(timezone.utc).isoformat(),)).rowcount


def backup(source, destination):
    source=Path(source).expanduser().resolve(); destination=Path(destination).expanduser().resolve()
    if not source.is_file(): raise ValueError('Source database does not exist')
    if source == destination or destination.exists(): raise ValueError('Choose a new backup file')
    if not destination.parent.is_dir(): raise ValueError('Backup directory does not exist')
    # Reserve a private destination before SQLite opens it; never overwrite a backup.
    fd=os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600); os.close(fd)
    try:
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(str(destination))) as dst:
            src.backup(dst)
            if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok': raise RuntimeError('Backup integrity check failed')
    except BaseException:
        destination.unlink(missing_ok=True); raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    exp=sub.add_parser('expire'); exp.add_argument('database')
    copy=sub.add_parser('backup'); copy.add_argument('database'); copy.add_argument('destination')
    args=parser.parse_args()
    if args.command=='expire': print(f'Expired {expire_pending(args.database)} pending reservations')
    else: backup(args.database,args.destination); print('Backup completed and integrity checked')

if __name__=='__main__': main()
