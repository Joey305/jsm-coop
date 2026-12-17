"""Private, limited production health checks; alerts contain no customer data."""
import hashlib
import json
import os
import shutil
import smtplib
import sqlite3
import subprocess
import time
import urllib.request
from email.message import EmailMessage
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from deploy.randy_commerce.nexus_monitor import snapshot as nexus_snapshot


def health_ok():
    # A service can be active while its worker is still starting after a restart.
    for attempt in range(3):
        try:
            with urllib.request.urlopen('http://127.0.0.1:8801/healthz', timeout=5) as response:
                if response.status == 200:
                    return True
        except Exception:
            pass
        if attempt < 2:
            time.sleep(2)
    return False


def database_issues(path):
    issues = []
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        checks = (
            ('payment requires reconciliation', "SELECT count(*) FROM orders WHERE status='payment_uncertain'"),
            ('refund requires reconciliation', "SELECT (SELECT count(*) FROM refunds WHERE status='uncertain')+(SELECT count(*) FROM refund_adjustments WHERE status='uncertain')"),
            ('notification requires review', "SELECT count(*) FROM notifications WHERE status IN ('uncertain','retry')"),
        )
        for label, query in checks:
            if db.execute(query).fetchone()[0]: issues.append(label)
        pending = db.execute("SELECT count(*) FROM notifications WHERE status IN ('pending','retry','uncertain','sending')").fetchone()[0]
    return issues, pending


def check():
    issues = []
    if datetime.now(ZoneInfo('America/New_York')).year > 2026:
        issues.append('2026 state threshold table requires current-year review')
    for unit in ('jsm-commerce-production-staging.service', 'jsm-commerce-production-admin.service'):
        if subprocess.run(['systemctl', '--user', 'is-active', '--quiet', unit], check=False).returncode:
            issues.append(unit + ' is not active')
    if not health_ok():
        issues.append('commerce health check failed')
    try:
        db_issues, pending = database_issues(os.environ['JSM_COMMERCE_DB_PATH'])
        issues.extend(db_issues)
        for state in nexus_snapshot(os.environ['JSM_COMMERCE_DB_PATH'], record=True):
            if state['level']:
                issues.append(f"{state['state']} sales threshold {'review notice' if state['level'] == 95 else 'warning'} ({state['level']}%)")
        if pending and subprocess.run(['systemctl', '--user', 'is-active', '--quiet', 'jsm-commerce-production-email.service'], check=False).returncode:
            issues.append('notification worker is not active with queued notifications')
    except Exception:
        issues.append('commerce database check failed')
    journal = subprocess.run(['journalctl', '--user', '-u', 'jsm-commerce-production-staging.service',
                              '--since', '10 minutes ago', '--no-pager', '-o', 'cat'],
                             capture_output=True, text=True, check=False, timeout=10)
    if journal.returncode:
        issues.append('webhook log check failed')
    elif any(message in journal.stdout for message in (
            'Webhook verification unavailable', 'Webhook reconciliation needs retry',
            'Refund needs manual reconciliation', 'Verified capture reversal requires manual reconciliation')):
        issues.append('webhook requires administrator investigation')
    disk = shutil.disk_usage(str(Path(os.environ['JSM_COMMERCE_DB_PATH']).parent))
    if disk.free < max(1024 ** 3, disk.total // 20): issues.append('commerce storage is low')
    return sorted(issues)


def main():
    os.umask(0o077)
    issues = check()
    state = Path.home() / 'jsm-commerce-production' / 'data' / 'monitor-state.json'
    if not issues:
        state.unlink(missing_ok=True)
        return
    digest = hashlib.sha256('\n'.join(issues).encode()).hexdigest()
    try: previous = json.loads(state.read_text())
    except (OSError, ValueError): previous = {}
    if previous.get('digest') == digest and time.time() - previous.get('sent_at', 0) < 86400:
        return
    msg = EmailMessage()
    msg['Subject'] = 'JSM commerce requires administrator attention'
    msg['From'] = os.environ['COMMERCE_MAIL_FROM']
    msg['To'] = os.environ['COMMERCE_ADMIN_INBOX']
    msg.set_content('Review the private commerce administration and service logs.\n\n' + '\n'.join('- ' + issue for issue in issues))
    with smtplib.SMTP(os.environ['COMMERCE_SMTP_HOST'], int(os.environ['COMMERCE_SMTP_PORT']), timeout=20) as smtp:
        smtp.ehlo(); smtp.starttls(); smtp.ehlo()
        smtp.login(os.environ['COMMERCE_SMTP_USERNAME'], os.environ['COMMERCE_SMTP_PASSWORD'])
        smtp.send_message(msg)
    temporary = state.with_suffix('.tmp')
    temporary.write_text(json.dumps({'digest': digest, 'sent_at': time.time()}))
    os.replace(temporary, state)


if __name__ == '__main__': main()
