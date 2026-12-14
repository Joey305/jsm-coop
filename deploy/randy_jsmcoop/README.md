# JSM Cooperative Randy Analytics Receiver

This folder contains the Randy-side Flask route bundle for JSM Cooperative's remote first-party analytics database.

It is meant to be added to the existing Randy Flask service. Do not replace the current Randy app, backup receiver, Mindful Diabetes route, or other tool routes.

Copy these files to Randy:

- `jsm_analytics_routes.py`
- the repository root `jsm_analytics.py`

Suggested Randy location:

```text
/home/jxs794/PROTAC_BUILDER/JSMcoop
```

Suggested environment variables on Randy:

```bash
export JSM_ANALYTICS_DB_PATH="/home/jxs794/PROTAC_BUILDER/JSMcoop/jsm_analytics.sqlite3"
```

Token behavior:

- If Randy already has a shared `RANDY_API_TOKEN`, this route accepts that token automatically.
- If you want a JSM-specific token later, set `JSM_ANALYTICS_API_TOKEN`.
- Heroku's `ANALYTICS_REMOTE_API_TOKEN` must match whichever token Randy is accepting.

Register the blueprint in the Randy Flask app:

```python
from JSMcoop.jsm_analytics_routes import create_blueprint as create_jsm_analytics_blueprint

app.register_blueprint(create_jsm_analytics_blueprint())
```

This adds only the `/jsm-coop/analytics/...` route group.

The blueprint serves:

```text
/jsm-coop/analytics/events
/jsm-coop/analytics/events/batch
/jsm-coop/analytics/summary
/jsm-coop/analytics/events/export
/jsm-coop/analytics/health
```

Heroku should point to:

```text
ANALYTICS_REMOTE_BASE_URL=https://randy.rove-vernier.ts.net/jsm-coop/analytics
```

## Cookbook sandbox storage experiment

`cookbook_inventory.py` is a local, **unconnected** prototype for a separate
SQLite database on RANDY. It implements initial allocation, fixed sandbox
pricing, and serialized reservation creation. It is not an HTTP service and
does not replace the PostgreSQL backend used by the existing checkout. It does
not process or reconcile payments, release reservations, handle fulfillment,
or store customer information. Do not deploy it or use it for real orders.

The existing website cannot access RANDY's SQLite file through the analytics
API. Completing this approach requires a separately authenticated commerce API
with transactional payment-state transitions, idempotent requests and safe
recovery from timeouts; using the analytics token or exposing raw SQL would not
provide an appropriate boundary. Until those pieces and end-to-end tests exist,
the existing PostgreSQL-only sandbox remains unchanged.

Use a separate file on local persistent storage with restricted permissions,
reliable backups made with SQLite's backup API (including recovery tests), and
an operational plan for RANDY outages. Never copy a live SQLite file alone while
WAL mode is active. RANDY being persistent does not by itself establish backup,
availability, or payment readiness.

Run the isolated prototype tests with:

```sh
python3 -m unittest tests/test_randy_cookbook_inventory.py -v
```
