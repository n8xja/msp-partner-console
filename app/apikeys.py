"""API keys for programs that read the Tenant API.

Each consuming tool has its own key. Keys are long random values, shown once and stored only as a
SHA-256 hash (a fast hash is safe for random keys; passwords use bcrypt instead).

Command line (run through add-api-client.sh):
    add NAME [--days N]   create a key for a new tool
    rotate NAME           new key; the old one keeps working for API_KEY_OVERLAP_DAYS
    revoke NAME           stop all of the tool's keys at once
    list                  show tools, key prefixes, expiry and last use
"""
import argparse
import datetime as dt
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import sys
from contextlib import closing

from . import config

KEY_PREFIX = "mpc_"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
SCHEMA = """
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    client TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    key_prefix TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    last_used_at TEXT,
    last_ip TEXT
);
CREATE INDEX IF NOT EXISTS ix_api_keys_client ON api_keys(client);
"""


def _now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def _iso(t):
    return t.isoformat().replace("+00:00", "Z")


def _parse(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def _hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


_schema_ready = set()


def connect():
    config.API_DIR.mkdir(parents=True, exist_ok=True)
    path = config.API_DIR / "keys.db"
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    if path not in _schema_ready:  # once per process, not on every request
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        _schema_ready.add(path)
    return con


def audit(action, client, detail="", who=None):
    """Append key changes to api-data/audit.log: who, what, which tool. Never the key itself."""
    who = who or os.environ.get("OPERATOR") or "unknown"
    line = (f"{dt.datetime.now().isoformat(timespec='seconds')} {action} client={client!r} "
            f"by={who!r} {detail}").rstrip()
    try:
        with open(config.API_DIR / "audit.log", "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def check_name(name):
    if not NAME_RE.match(name or ""):
        raise ValueError("Use 1 to 64 letters, numbers, dots, dashes or underscores, starting with a letter or number.")
    return name


def _new_key(con, client, days):
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    now = _now()
    con.execute("INSERT INTO api_keys(client,key_hash,key_prefix,created_at,expires_at) VALUES(?,?,?,?,?)",
                (client, _hash(key), key[:12], _iso(now), _iso(now + dt.timedelta(days=days))))
    con.commit()
    return key


def active_keys(con, client):
    now = _iso(_now())
    return con.execute("SELECT * FROM api_keys WHERE client=? AND revoked_at IS NULL AND expires_at > ? "
                       "ORDER BY id", (client, now)).fetchall()


def _check_days(days):
    days = config.API_KEY_LIFETIME_DAYS if days is None else days
    if not 1 <= days <= 3650:
        raise ValueError("Days must be between 1 and 3650.")
    return days


def add(client, days=None):
    check_name(client)
    days = _check_days(days)
    with closing(connect()) as con, con:
        if active_keys(con, client):
            raise ValueError(f"'{client}' already has a working key. Use rotate to replace it, or revoke it first.")
        return _new_key(con, client, days)


def rotate(client, days=None):
    check_name(client)
    days = _check_days(days)
    with closing(connect()) as con, con:
        old = active_keys(con, client)
        if not old:
            raise ValueError(f"'{client}' has no working key to rotate. Use add instead.")
        cutoff = _iso(_now() + dt.timedelta(days=config.API_KEY_OVERLAP_DAYS))
        con.execute("UPDATE api_keys SET expires_at=MIN(expires_at, ?) WHERE client=? AND revoked_at IS NULL",
                    (cutoff, client))
        return _new_key(con, client, days)


def revoke(client):
    check_name(client)
    with closing(connect()) as con, con:
        n = con.execute("UPDATE api_keys SET revoked_at=? WHERE client=? AND revoked_at IS NULL",
                        (_iso(_now()), client)).rowcount
        con.commit()
        return n


def clients():
    """One row per tool: its newest key and when it was last used."""
    with closing(connect()) as con, con:
        rows = con.execute("SELECT * FROM api_keys ORDER BY client, id").fetchall()
    now = _now()
    out = {}
    for r in rows:
        exp = _parse(r["expires_at"])
        status = "Revoked" if r["revoked_at"] else ("Expired" if exp <= now else "Active")
        c = out.setdefault(r["client"], {"Tool": r["client"], "Working keys": 0, "Last used": None, "Last IP": None})
        if status == "Active":
            c["Working keys"] += 1
        if r["last_used_at"] and (c["Last used"] is None or r["last_used_at"] > c["Last used"]):
            c["Last used"], c["Last IP"] = r["last_used_at"], r["last_ip"]
        c.update({"Newest key": r["key_prefix"] + "…", "Created": r["created_at"][:10], "Expires": r["expires_at"][:10],
                  "Days left": max((exp - now).days, 0) if status == "Active" else 0, "Status": status})
    return list(out.values())


def verify(key, ip=None):
    """Return the tool name for a working key, or None. Records last use at most once a minute."""
    if not key or not key.startswith(KEY_PREFIX) or len(key) > 200:
        return None
    h = _hash(key)
    with closing(connect()) as con, con:
        r = con.execute("SELECT * FROM api_keys WHERE key_hash=?", (h,)).fetchone()
        if not r or not hmac.compare_digest(r["key_hash"], h):
            return None
        now = _now()
        if r["revoked_at"] or _parse(r["expires_at"]) <= now:
            return None
        last = _parse(r["last_used_at"])
        if last is None or (now - last).total_seconds() >= 60 or r["last_ip"] != ip:
            con.execute("UPDATE api_keys SET last_used_at=?, last_ip=? WHERE id=?", (_iso(now), ip, r["id"]))
            con.commit()
        return r["client"]


def main(argv=None):
    p = argparse.ArgumentParser(prog="add-api-client.sh", description="Manage Tenant API keys")
    sub = p.add_subparsers(dest="cmd", required=True)
    for cmd in ("add", "rotate"):
        s = sub.add_parser(cmd)
        s.add_argument("name")
        s.add_argument("--days", type=int, default=None)
    sub.add_parser("revoke").add_argument("name")
    sub.add_parser("list")
    a = p.parse_args(argv)
    try:
        if a.cmd in ("add", "rotate"):
            key = add(a.name, a.days) if a.cmd == "add" else rotate(a.name, a.days)
            audit(a.cmd, a.name, f"prefix={key[:12]}")
            out = os.environ.get("KEY_OUT")
            if out:
                # The script shows the key from this private file, so it never enters Docker's logs
                fd = os.open(out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(key + "\n")
                print(f"Created a key for '{a.name}'.")
            else:
                print(f"\nAPI key for '{a.name}' (shown ONCE; copy it now into that tool's settings):\n\n    {key}\n")
            if a.cmd == "rotate":
                print(f"The previous key keeps working for {config.API_KEY_OVERLAP_DAYS} days, then stops. "
                      "If a key was exposed, use revoke and then add instead, so the old key stops now.")
        elif a.cmd == "revoke":
            n = revoke(a.name)
            audit("revoke", a.name, f"keys={n}")
            print(f"Revoked {n} key(s) for '{a.name}'." if n else f"'{a.name}' had no keys to revoke.")
        else:
            rows = clients()
            if not rows:
                print("No API clients yet. Create one with: bash add-api-client.sh add NAME")
            for r in rows:
                print(f"{r['Tool']:<24} {r['Status']:<8} key {r['Newest key']:<14} expires {r['Expires']} "
                      f"({r['Days left']} days)  last used {r['Last used'] or 'never'}")
    except ValueError as e:
        sys.exit(f"Not done: {e}")


if __name__ == "__main__":
    main()
