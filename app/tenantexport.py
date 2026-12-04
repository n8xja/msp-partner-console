"""The tenant list shared with other tools through the Tenant API.

The collector (and the purge tool) write a small file with only what the API may share. The API
container can read this file and its own key store, and nothing else: it never sees the main
database, billing data, prices or any Sophos credential.
"""
import datetime as dt
import json
import os
import re
import tempfile

from . import config

FIELDS = ("id", "name", "displayName", "billingType", "dataRegion", "apiHost",
          "active", "readable", "firstSeen", "lastSeen", "productCodes")


PRODUCT_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,63}$")


def clean_code(code):
    """An upper-case Sophos product code, or None if the value doesn't look like one."""
    if not isinstance(code, str):
        return None
    code = code.strip().upper()
    return code if PRODUCT_CODE_RE.match(code) else None


def _codes(t):
    """Product codes as a list, always [] for inactive tenants. None (left out of the export) when
    unknown for an active tenant, for example one not collected since the console learned to store
    codes, so tools can tell "unknown" from "none"."""
    if not t["active"]:
        return []
    try:
        codes = json.loads(t["product_codes"]) if t["product_codes"] is not None else None
    except ValueError:
        codes = None
    if not isinstance(codes, list):
        return None
    return sorted({c for c in map(clean_code, codes) if c})


def export_path():
    return config.API_DIR / "tenants.json"


def build(con):
    """Everything the API serves, from the main database."""
    last = con.execute("SELECT started_at, finished_at, status FROM runs "
                       "WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    last_ok = con.execute("SELECT finished_at FROM runs WHERE status='ok' ORDER BY id DESC LIMIT 1").fetchone()
    tenants = []
    for t in con.execute("SELECT id, name, billing_type, api_host, data_region, updated_at, "
                         "first_seen, active, readable, sophos_name, product_codes FROM tenants ORDER BY name"):
        row = {
            "id": t["id"],
            "name": t["sophos_name"] or t["name"],
            "displayName": t["name"],
            "billingType": t["billing_type"],
            "dataRegion": t["data_region"],
            "apiHost": t["api_host"],
            "active": bool(t["active"]),
            "readable": bool(t["readable"]) if t["active"] else None,
            "firstSeen": t["first_seen"],
            "lastSeen": (t["updated_at"] or "")[:10] or None,
        }
        codes = _codes(t)
        if codes is not None:
            row["productCodes"] = codes
        tenants.append(row)
    return {
        "exportedAt": dt.datetime.now().isoformat(timespec="seconds"),
        "lastCollection": {
            "startedAt": last["started_at"] if last else None,
            "finishedAt": last["finished_at"] if last else None,
            "status": last["status"] if last else None,
        },
        "lastSuccessfulCollection": last_ok["finished_at"] if last_ok else None,
        "tenants": tenants,
    }


def write(con):
    """Write the export atomically, so the API never reads a half-written file."""
    path = export_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(build(con), indent=1)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tenants-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
