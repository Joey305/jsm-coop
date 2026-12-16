"""Owner-run credential transfer. Secrets are read without echo and never printed."""
import getpass
import json
import subprocess
import sys

REMOTE = r'''
import json, os, pathlib, re, subprocess, sys, tempfile
import requests

data = json.load(sys.stdin)
client, secret = data['client'], data['secret']
if not all(re.fullmatch(r'[A-Za-z0-9_-]{20,200}', x) for x in (client, secret)):
    raise SystemExit('Credential format is invalid; existing configuration unchanged.')
base = pathlib.Path.home() / 'jsm-commerce-production'
env = base / 'config' / 'paypal.env'
production = base / 'config' / 'production.env'
settings = dict(line.split('=', 1) for line in production.read_text().splitlines() if '=' in line and not line.startswith('#'))
gate = pathlib.Path(settings['COOKBOOK_PRODUCTION_GATE_FILE'].strip('"\''))
if settings.get('COOKBOOK_PRODUCTION_RELEASE_QUALIFIED', '').strip('"\'') != '0' or gate.exists():
    raise SystemExit('Purchase gate is not closed; existing configuration unchanged.')
r = requests.post('https://api-m.paypal.com/v1/oauth2/token', auth=(client, secret), data={'grant_type':'client_credentials'}, timeout=20)
if not r.ok: raise SystemExit('Live OAuth failed; existing configuration unchanged.')
headers = {'Authorization':'Bearer ' + r.json()['access_token']}
w = requests.get('https://api-m.paypal.com/v1/notifications/webhooks', headers=headers, timeout=20)
if not w.ok: raise SystemExit('Webhook lookup failed; existing configuration unchanged.')
url = 'https://randy.rove-vernier.ts.net/cookbook-order/paypal/cookbooks/webhook/'
required = {'PAYMENT.CAPTURE.COMPLETED', 'PAYMENT.CAPTURE.REFUNDED', 'PAYMENT.CAPTURE.REVERSED'}
matches = [x for x in w.json().get('webhooks', []) if x.get('url') == url and required.issubset({e['name'] for e in x.get('event_types', [])})]
if len(matches) != 1: raise SystemExit('Dedicated webhook was not found; existing configuration unchanged.')
webhook = matches[0]['id']
if not re.fullmatch(r'[A-Za-z0-9]{1,100}', webhook): raise SystemExit('Invalid webhook identifier.')
os.umask(0o077)
backup = env.with_name('paypal.env.before-dedicated-app')
if not backup.exists():
    fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as f: f.write(env.read_text())
fd, temp = tempfile.mkstemp(prefix='.paypal-', dir=env.parent)
try:
    with os.fdopen(fd, 'w') as f:
        f.write('COOKBOOK_LIVE_PAYPAL_CLIENT_ID='+client+'\nCOOKBOOK_LIVE_PAYPAL_SECRET='+secret+'\nCOOKBOOK_LIVE_PAYPAL_WEBHOOK_ID='+webhook+'\n')
    os.replace(temp, env)
finally:
    if os.path.exists(temp): os.unlink(temp)
result = subprocess.run(['systemctl', '--user', 'restart', 'jsm-commerce-production-staging.service', 'jsm-commerce-production-admin.service'])
if result.returncode: raise SystemExit('Credentials installed, but service restart failed; inspect RANDY.')
print('Dedicated live credentials authenticated and webhook verified. Staging services restarted; purchase gate remains closed.')
'''


def main():
    print('Paste the dedicated PayPal app Client ID, then its Secret key. Input is hidden.')
    client = getpass.getpass('Client ID: ').strip()
    secret = getpass.getpass('Secret key: ').strip()
    if not client or not secret:
        raise SystemExit('No credentials supplied; nothing changed.')
    try:
        result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', 'randy',
                                 '/home/jxs794/jsm-commerce-sandbox/venv/bin/python', '-c', __import__('shlex').quote(REMOTE)],
                                input=json.dumps({'client': client, 'secret': secret}), text=True, timeout=90)
    except (OSError, subprocess.TimeoutExpired):
        raise SystemExit('SSH failed or timed out; inspect RANDY before retrying.')
    sys.exit(result.returncode)


if __name__ == '__main__': main()
