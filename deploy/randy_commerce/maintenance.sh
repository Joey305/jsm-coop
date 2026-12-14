#!/bin/sh
set -eu
base="$HOME/jsm-commerce-sandbox"
"$base/venv/bin/python" "$base/app/commerce_maintenance.py" expire "$JSM_COMMERCE_DB_PATH"
"$base/venv/bin/python" "$base/app/commerce_maintenance.py" backup "$JSM_COMMERCE_DB_PATH" "$base/backups/commerce-$(date -u +%Y%m%dT%H%M%SZ).sqlite3"
