"""SQLite storage. One file (sophos.db) in the data folder."""
import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT, finished_at TEXT, status TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS tenants (
    id TEXT PRIMARY KEY, name TEXT, billing_type TEXT, api_host TEXT,
    data_region TEXT, updated_at TEXT
);
-- One row per tenant / product / day: live license counts (Flex usage)
CREATE TABLE IF NOT EXISTS license_snapshots (
    snap_date TEXT, tenant_id TEXT, product_code TEXT, product_name TEXT,
    license_type TEXT, count INTEGER,
    PRIMARY KEY (snap_date, tenant_id, product_code)
);
-- The monthly usage report, as published by Sophos (one row per report line)
CREATE TABLE IF NOT EXISTS billing_lines (
    month TEXT, line_no INTEGER, account_id TEXT, account_name TEXT,
    serial TEXT, product_code TEXT, product_description TEXT,
    product_group TEXT, sku TEXT, quantity REAL, unit_price REAL,
    PRIMARY KEY (month, line_no)
);
CREATE TABLE IF NOT EXISTS billing_months (
    month TEXT PRIMARY KEY, fetched_at TEXT, line_count INTEGER
);
-- Firewalls registered in Central, per day
CREATE TABLE IF NOT EXISTS fw_inventory (
    snap_date TEXT, serial TEXT, tenant_id TEXT, hostname TEXT, model TEXT,
    connected INTEGER, suspended INTEGER, cluster_status TEXT, cluster_peers TEXT,
    PRIMARY KEY (snap_date, serial)
);
-- Firewall licenses (all subscriptions on each serial), per day
CREATE TABLE IF NOT EXISTS fw_licenses (
    snap_date TEXT, serial TEXT, tenant_id TEXT, model TEXT, last_seen TEXT,
    licenses_json TEXT,
    PRIMARY KEY (snap_date, serial)
);
CREATE TABLE IF NOT EXISTS tenant_license_items (
    snap_date TEXT, tenant_id TEXT, licenses_json TEXT,
    PRIMARY KEY (snap_date, tenant_id)
);
CREATE INDEX IF NOT EXISTS ix_ls_date ON license_snapshots(snap_date);
CREATE INDEX IF NOT EXISTS ix_bl_month ON billing_lines(month);
"""


def connect():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DB_PATH, timeout=60)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    _migrate(con)
    return con


# Columns added after the first release. Older databases get them on first connect.
_TENANT_COLUMNS = {
    "first_seen": "TEXT",       # first date the console saw this tenant
    "active": "INTEGER",        # 1 = returned by Sophos on the latest successful collection
    "readable": "INTEGER",      # 0 = Sophos refused access to this tenant on the latest collection
    "sophos_name": "TEXT",      # the tenant's own name in Sophos ('name' holds the show-as name)
    "product_codes": "TEXT",    # JSON list of Sophos product codes on the tenant list; NULL = not collected yet
}


def _migrate(con):
    have = {r[1] for r in con.execute("PRAGMA table_info(tenants)")}
    added = [c for c in _TENANT_COLUMNS if c not in have]
    for col in added:
        con.execute(f"ALTER TABLE tenants ADD COLUMN {col} {_TENANT_COLUMNS[col]}")  # names are constants above
    if "first_seen" in added:
        # Fill first seen from the earliest data held for each tenant
        con.execute("""
            UPDATE tenants SET first_seen = (
                SELECT MIN(d) FROM (
                    SELECT MIN(snap_date) d FROM license_snapshots WHERE tenant_id = tenants.id
                    UNION ALL SELECT MIN(month) || '-01' FROM billing_lines WHERE account_id = tenants.id
                    UNION ALL SELECT substr(updated_at, 1, 10)
                ) WHERE d IS NOT NULL)""")
    if "active" in added:
        con.execute("UPDATE tenants SET active = 1, readable = 1")
    if added:
        con.commit()


@contextmanager
def session():
    con = connect()
    try:
        yield con
        con.commit()
    finally:
        con.close()
