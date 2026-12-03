#!/usr/bin/env python3
"""A small, complete Tenant API client to copy into a new tool. Needs: pip install requests

Settings (environment variables):
  TENANT_API_URL   https://partner-console-api:8443   (mock: http://127.0.0.1:8099)
  TENANT_API_KEY   the tool's key                      (mock: mpc_demo_key)
  TENANT_API_CA    /certs/api-ca.crt                   (not used for the local http mock)

Safety rules built in (keep them when you copy this):
- HTTPS with api-ca.crt everywhere; plain http is refused except to this computer (the mock).
- The key is never printed, logged or put in an error message.
- Only network problems, 429 and 5xx are retried; waits are capped; 4xx and certificate errors are not retried.
- Tenant IDs are checked before they go into a URL; "not found" is decided by the status code only.
"""
import os
import re
import sys
import time
from urllib.parse import urlsplit

import requests

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
KEY_RE = re.compile(r"^mpc_[A-Za-z0-9_-]{8,200}$")
TENANT_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
TIMEOUT = (5, 15)          # seconds to connect, seconds to read
MAX_WAIT = 300             # never wait longer than this between retries


class TenantApiError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _settings():
    url = os.environ.get("TENANT_API_URL", "https://partner-console-api:8443").strip().rstrip("/")
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme == "http" and parts.hostname not in LOCAL_HOSTS:
        raise SystemExit("TENANT_API_URL must use https:// (plain http is only allowed to this computer, for the mock).")
    if scheme not in ("http", "https"):
        raise SystemExit("TENANT_API_URL must start with https://")
    key = os.environ.get("TENANT_API_KEY", "").strip()
    if not KEY_RE.match(key):
        raise SystemExit("TENANT_API_KEY is missing or not in the expected format (it starts with mpc_).")
    verify = True
    if scheme == "https":
        verify = os.environ.get("TENANT_API_CA", "/certs/api-ca.crt").strip()
        if not os.path.isfile(verify):
            raise SystemExit(f"TENANT_API_CA file not found: {verify}")
    return url, key, verify


URL, KEY, VERIFY = _settings()


def _wait_seconds(header, default=60):
    try:
        n = int(header)
    except (TypeError, ValueError):
        n = default
    return min(max(n, 1), MAX_WAIT)


def _get(path, params=None, attempts=4):
    """GET with the retry rules from API.md."""
    for attempt in range(1, attempts + 1):
        try:
            r = requests.get(URL + path, params=params, timeout=TIMEOUT, verify=VERIFY, allow_redirects=False,
                             headers={"Authorization": f"Bearer {KEY}"})
        except (requests.ConnectionError, requests.Timeout) as e:
            if isinstance(e, requests.exceptions.SSLError):
                raise TenantApiError("Certificate check failed: is TENANT_API_CA the console's api-ca.crt?") from None
            if attempt == attempts:
                raise TenantApiError("Tenant API unreachable (network error or timeout)") from None
            time.sleep(min(2 ** attempt, MAX_WAIT))
            continue
        except requests.RequestException:
            raise TenantApiError("Tenant API request could not be made; check the settings") from None
        if r.status_code == 200:
            return r.json()
        if r.status_code == 429 and attempt < attempts:
            time.sleep(_wait_seconds(r.headers.get("Retry-After")))
            continue
        if r.status_code >= 500 and attempt < attempts:
            time.sleep(min(2 ** attempt * (30 if r.status_code == 503 else 1), MAX_WAIT))
            continue
        try:
            message = str(r.json().get("error", ""))[:200]
        except ValueError:
            message = ""
        raise TenantApiError(f"Tenant API returned {r.status_code}: {message}", status=r.status_code)
    raise TenantApiError("Tenant API: gave up after retries")


def status():
    return _get("/api/v1/status")


def tenants(billing_type=None, region=None, group=None, include_inactive=False, fields=None):
    params = {k: v for k, v in {"billingType": billing_type, "region": region, "group": group,
                                "include": "inactive" if include_inactive else None,
                                "fields": ",".join(fields) if fields else None}.items() if v is not None}
    return _get("/api/v1/tenants", params)["tenants"]


def tenant(tenant_id):
    """One tenant by ID (active or inactive), or None only when the API says it doesn't exist (404)."""
    if not TENANT_ID_RE.match(tenant_id or ""):
        raise ValueError("Not a valid tenant ID")
    try:
        return _get(f"/api/v1/tenants/{tenant_id}")["tenant"]
    except TenantApiError as e:
        if e.status == 404:
            return None
        raise


if __name__ == "__main__":
    s = status()
    if s["stale"]:
        # A real tool must STOP here (or only report), not act on old data.
        print("WARNING: the tenant list is more than 48 hours old; not acting on it.")
        sys.exit(2)
    for t in tenants(billing_type="usage"):
        flag = "" if t["readable"] else "  (Sophos refuses access; skip this tenant)"
        print(f"{t['id']}  {t['displayName']:<30} {t['dataRegion'] or '-':<6} group={t['group']}{flag}")
