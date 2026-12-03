"""Removes the stored data of tenants that are no longer active (run with purge-tenants.sh).

Safety rules:
- An ACTIVE tenant is never removed. There is no option to override this.
- It refuses to run unless the latest data collection succeeded, so a failed collection can't make
  every tenant look inactive.
- It shows exactly what will be removed and asks you to type yes.
- It saves a backup copy of the database first (data/backups/).
- Billing history (monthly usage-report lines) is always kept, so past bills never change.
"""
import argparse
import datetime as dt
import logging
import os
import sqlite3
import sys

from . import config, db, tenantexport

log = logging.getLogger("purge")
# Even for a single named tenant, it must have been missing from Sophos this long. One odd listing
# from Sophos must never be enough to delete a customer that is really still there.
MIN_INACTIVE_DAYS = 30
# Tables holding per-tenant data that a purge removes. Billing lines are deliberately NOT here.
TABLES = {
    "license_snapshots": "Daily license counts",
    "tenant_license_items": "License lists",
    "fw_inventory": "Firewall records",
    "fw_licenses": "Firewall licenses",
}


def latest_run(con):
    return con.execute("SELECT * FROM runs WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()


def find(con, days=None, tenant_id=None):
    """Tenants to purge, with how much data each has. Raises ValueError when refused."""
    run = latest_run(con)
    if not run or run["status"] != "ok":
        raise ValueError("The latest data collection did not succeed, so 'inactive' can't be trusted. "
                         "Fix the collection (see Data status) and try again after a successful run.")
    today = dt.date.today()
    if tenant_id:
        t = con.execute("SELECT * FROM tenants WHERE id=?", (tenant_id,)).fetchone()
        if not t:
            raise ValueError(f"No tenant with ID {tenant_id}.")
        if t["active"]:
            raise ValueError(f"'{t['name']}' is ACTIVE (Sophos still returns it). Active tenants are never removed.")
        last = (t["updated_at"] or "")[:10]
        if last and (today - dt.date.fromisoformat(last)).days < MIN_INACTIVE_DAYS:
            raise ValueError(f"'{t['name']}' has been inactive for less than {MIN_INACTIVE_DAYS} days "
                             f"(last seen {last}). Try again later.")
        rows = [t]
    else:
        days = config.TENANT_PURGE_AFTER_DAYS if days is None else days
        if days < MIN_INACTIVE_DAYS:
            raise ValueError(f"--inactive-for must be at least {MIN_INACTIVE_DAYS} days.")
        cutoff = (today - dt.timedelta(days=days)).isoformat()
        rows = con.execute("SELECT * FROM tenants WHERE active=0 AND substr(updated_at,1,10) <= ? ORDER BY name",
                           (cutoff,)).fetchall()
    out = []
    for t in rows:
        if t["active"]:  # belt and braces
            continue
        last = (t["updated_at"] or "")[:10]
        counts = {label: con.execute(f"SELECT COUNT(*) FROM {table} WHERE tenant_id=?", (t["id"],)).fetchone()[0]
                  for table, label in TABLES.items()}  # table names are constants above
        out.append({"id": t["id"], "name": t["name"], "last_seen": last,
                    "inactive_days": (today - dt.date.fromisoformat(last)).days if last else None, "counts": counts})
    return out


def backup(con):
    d = config.DATA_DIR / "backups"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"sophos-before-purge-{dt.datetime.now():%Y%m%d-%H%M%S}.db"
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))  # private from the first byte
    dst = sqlite3.connect(path)
    with dst:
        con.backup(dst)
    dst.close()
    path.chmod(0o600)
    return path


def purge(con, items):
    ids = [i["id"] for i in items]
    with con:
        con.execute("BEGIN IMMEDIATE")  # hold the write lock: the collector can't change a tenant mid-purge
        for i in ids:
            if con.execute("SELECT active FROM tenants WHERE id=?", (i,)).fetchone()[0]:
                raise ValueError("A tenant became active while purging; nothing was removed.")
            for table in TABLES:
                con.execute(f"DELETE FROM {table} WHERE tenant_id=?", (i,))
            con.execute("DELETE FROM tenants WHERE id=? AND active=0", (i,))
    tenantexport.write(con)


def show(items):
    print(f"\n{'Tenant':<40} {'Tenant ID':<38} {'Last seen':<11} {'Inactive':>9}  Rows to remove")
    for i in items:
        rows = ", ".join(f"{k}: {v}" for k, v in i["counts"].items() if v) or "none"
        print(f"{i['name'][:39]:<40} {i['id']:<38} {i['last_seen'] or '?':<11} "
              f"{(str(i['inactive_days']) + ' days') if i['inactive_days'] is not None else '?':>9}  {rows}")
    print("\nBilling history (past usage-report lines) is kept for every tenant.")


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="purge-tenants.sh",
                                description="Remove stored data for tenants Sophos no longer returns.")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--inactive-for", type=int, metavar="DAYS",
                   help=f"tenants inactive at least this many days (default {config.TENANT_PURGE_AFTER_DAYS})")
    g.add_argument("--tenant", metavar="TENANT_ID", help="one specific inactive tenant")
    p.add_argument("--dry-run", action="store_true", help="show what would be removed, remove nothing")
    a = p.parse_args(argv)
    con = db.connect()
    try:
        items = find(con, a.inactive_for, a.tenant)
    except ValueError as e:
        sys.exit(f"Not done: {e}")
    if not items:
        print("Nothing to purge: no inactive tenants match.")
        return
    show(items)
    if a.dry_run:
        print(f"\nDry run: {len(items)} tenant(s) would be removed. Nothing was changed.")
        return
    try:
        answer = input(f"\nRemove the stored data for these {len(items)} tenant(s)? Type yes to continue: ")
    except EOFError:
        answer = ""
    if answer.strip().lower() != "yes":
        print("Cancelled. Nothing was changed.")
        return
    path = backup(con)
    print(f"Backup saved: data/backups/{path.name}")
    try:
        purge(con, items)
    except ValueError as e:
        sys.exit(f"Not done: {e}")
    who = os.environ.get("OPERATOR") or "unknown"
    for i in items:
        log.warning("purged tenant id=%s name=%s last_seen=%s rows=%s by=%s",
                    i["id"], i["name"], i["last_seen"], i["counts"], who)
    with open(config.DATA_DIR / "purge.log", "a") as f:
        for i in items:
            f.write(f"{dt.datetime.now().isoformat(timespec='seconds')} purged {i['id']} {i['name']!r} "
                    f"last_seen={i['last_seen']} rows={i['counts']} by={who!r}\n")
    print(f"Done. Removed {len(items)} tenant(s). A record was added to data/purge.log.")


if __name__ == "__main__":
    main()
