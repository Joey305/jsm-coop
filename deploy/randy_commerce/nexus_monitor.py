"""Conservative economic-nexus review signals; never changes checkout policy."""
import calendar
import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TABLE = json.loads(Path(__file__).with_name('nexus_thresholds_2026.json').read_text())
EXEMPT = frozenset(TABLE['no_sales_tax_states'])


def windows(state, period, today):
    year = today.year
    if period == 'prior_calendar_year':
        return [(date(year-1,1,1), date(year-1,12,31))]
    if period == 'current_or_prior_year':
        return [(date(year,1,1),today),(date(year-1,1,1),date(year-1,12,31))]
    if period == 'prior_12m':
        previous = date(year-1,today.month,min(today.day,calendar.monthrange(year-1,today.month)[1]))
        return [(previous+timedelta(days=1),today)]
    if period == '12m_ending_sep_30':
        end = date(year,9,30) if today > date(year,9,30) else date(year-1,9,30)
        return [(date(end.year-1,10,1),end)]
    if period in ('prior_12m_quarterly','prior_4_quarters'):
        # New York sales-tax quarters start in March, June, September, December.
        starts = (3,6,9,12) if state == 'NY' else (1,4,7,10)
        candidates = [date(y,m,1) for y in (year-1,year,year+1) for m in starts if date(y,m,1) <= today]
        current = max(candidates)
        end = current-timedelta(days=1)
        return [(date(current.year-1,current.month,1),end)]
    raise ValueError('Unsupported economic-nexus review period')


def snapshot(path, today=None, record=False):
    today = today or datetime.now(ZoneInfo('America/New_York')).date()
    result = []
    with sqlite3.connect(path, timeout=10) as db:
        db.row_factory = sqlite3.Row
        if record:
            db.execute('''CREATE TABLE IF NOT EXISTS nexus_notices (
                id INTEGER PRIMARY KEY, state TEXT NOT NULL, level INTEGER NOT NULL,
                period_start TEXT NOT NULL, period_end TEXT NOT NULL, period_key TEXT NOT NULL, created_at TEXT NOT NULL,
                UNIQUE(state,level,period_key))''')
        paused = {r['key'][len('nexus_pause:'):] for r in db.execute("SELECT key FROM commerce_settings WHERE key LIKE 'nexus_pause:%' AND value=1")}
        rules = dict(TABLE['state_thresholds'])
        # Alaska has no statewide sales tax, but participating localities use a
        # statewide $100,000 remote-seller test. Warn without permitting a pause.
        rules['AK'] = {'sales':100000,'transactions':None,'mode':'sales_only','period':'current_or_prior_year'}
        for state, rule in rules.items():
            if state == 'FL' or (state in EXEMPT and state != 'AK'): continue
            choices = []
            for start,end in windows(state,rule['period'],today):
                args=(state,start.isoformat(),end.isoformat())
                direct = db.execute('''SELECT COALESCE(SUM(o.subtotal_cents+o.shipping_cents),0),count(*)
                  FROM orders o JOIN customers c ON c.id=o.customer_id LEFT JOIN payments p ON p.order_id=o.id
                  WHERE upper(json_extract(c.address_json,'$.state'))=?
                  AND o.status IN ('capture_in_progress','payment_uncertain','paid','refunded')
                  AND substr(COALESCE(p.paid_at,o.created_at),1,10) BETWEEN ? AND ?''',args).fetchone()
                external = db.execute('''SELECT COALESCE(SUM(merchandise_cents),0),COALESCE(SUM(transaction_count),0)
                  FROM external_sales WHERE upper(state)=? AND sale_date BETWEEN ? AND ?''',args).fetchone()
                sales = direct[0]+external[0]; count = direct[1]+external[1]
                sales_ratio = sales/(rule['sales']*100)
                txn_ratio = count/rule['transactions'] if rule['transactions'] else 0
                ratio = min(sales_ratio,txn_ratio) if rule['mode']=='and' else max(sales_ratio,txn_ratio)
                choices.append((ratio,start,end,sales,count))
            ratio,start,end,sales,count=max(choices,key=lambda x:x[0])
            level = 95 if ratio >= TABLE['review_ratio'] else 80 if ratio >= TABLE['warning_ratio'] else 0
            if record and level:
                for threshold in (80,95):
                    if level >= threshold:
                        # Calendar windows dedupe by year; rolling windows by the
                        # end year so a daily roll does not flood the audit log.
                        db.execute('INSERT OR IGNORE INTO nexus_notices(state,level,period_start,period_end,period_key,created_at) VALUES(?,?,?,?,?,?)',
                            (state,threshold,start.isoformat(),end.isoformat(),str(end.year),datetime.now(ZoneInfo('UTC')).isoformat()))
            result.append({'state':state,'mode':rule['mode'],'sales_cents':sales,'transactions':count,
                'sales_threshold_cents':rule['sales']*100,'transaction_threshold':rule['transactions'],
                'period_start':start.isoformat(),'period_end':end.isoformat(),'level':level,'paused':state in paused,'can_pause':state not in EXEMPT})
    return result
