"""Encrypted off-host staging backup; run on the owner's authorized Mac.

The private backup key must already exist in ~/.codex/jsm-commerce-recovery.
A successful run verifies a decrypted temporary restore before publishing.
"""
import fcntl
import os
import pathlib
import shlex
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone

VAULT = pathlib.Path.home() / '.codex' / 'jsm-commerce-recovery'
REMOTE = r'''import io,os,pathlib,sqlite3,sys,tarfile
base=pathlib.Path.home()/"jsm-commerce-production"
p=base/"data/commerce.sqlite3"
src=sqlite3.connect("file:"+str(p)+"?mode=ro",uri=True)
dst=sqlite3.connect(":memory:");src.backup(dst)
if dst.execute("pragma integrity_check").fetchone()[0]!="ok":raise RuntimeError("database integrity check failed")
content=dst.serialize();src.close();dst.close()
with tarfile.open(fileobj=sys.stdout.buffer,mode="w|") as tar:
 info=tarfile.TarInfo("commerce.sqlite3");info.mode=0o600;info.size=len(content);tar.addfile(info,io.BytesIO(content))
 for name in ("production.env","paypal.env","email.env"):
  path=base/"config"/name
  if path.is_file():
   content=path.read_bytes();info=tarfile.TarInfo("config/"+name);info.mode=0o600;info.size=len(content);tar.addfile(info,io.BytesIO(content))
'''


def main():
    os.umask(0o077)
    VAULT.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(VAULT, 0o700)
    key = VAULT / 'backup.key'
    if not key.is_file() or key.stat().st_mode & 0o077:
        raise RuntimeError('Private backup key is missing or too broadly accessible')
    gpg = shutil.which('gpg') or '/opt/homebrew/bin/gpg'
    with (VAULT / 'backup.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with tempfile.TemporaryDirectory(prefix='backup-work-', dir=VAULT) as tmp:
            tmp = pathlib.Path(tmp)
            encrypted = tmp / 'backup.gpg'
            src = subprocess.Popen(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15',
                                    'randy', 'python3', '-c', shlex.quote(REMOTE)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                enc = subprocess.run([gpg, '--batch', '--yes', '--pinentry-mode', 'loopback',
                                      '--passphrase-file', str(key), '--symmetric', '--cipher-algo', 'AES256',
                                      '--output', str(encrypted)], stdin=src.stdout, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.PIPE, timeout=120)
                src.stdout.close()
                _, err = src.communicate(timeout=30)
            except BaseException:
                src.kill(); src.wait(); raise
            if src.returncode or enc.returncode:
                raise RuntimeError('Remote backup or encryption failed')
            restored = tmp / 'restored.tar'
            with restored.open('wb') as out:
                dec = subprocess.run([gpg, '--batch', '--quiet', '--pinentry-mode', 'loopback',
                                      '--passphrase-file', str(key), '--decrypt', str(encrypted)],
                                     stdout=out, stderr=subprocess.PIPE, timeout=120)
            if dec.returncode: raise RuntimeError('Backup decryption failed')
            with tarfile.open(restored, 'r') as archive:
                names = set(archive.getnames())
                if not {'commerce.sqlite3', 'config/production.env'}.issubset(names):
                    raise RuntimeError('Backup lacks required files')
                database = tmp / 'restored.sqlite3'
                with database.open('wb') as f:
                    shutil.copyfileobj(archive.extractfile('commerce.sqlite3'), f)
            with sqlite3.connect(database) as db:
                if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise RuntimeError('Restored database failed integrity check')
                if db.execute('SELECT environment FROM deployment_identity').fetchone() != ('production',):
                    raise RuntimeError('Unexpected deployment environment')
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            destination = VAULT / ('production-' + stamp + '.tar.gpg')
            os.chmod(encrypted, 0o600)
            os.replace(encrypted, destination)
            print('Encrypted off-host backup and isolated restore verified:', destination.name)


if __name__ == '__main__': main()
