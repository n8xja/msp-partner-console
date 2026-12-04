"""Tenant API: shares the console's tenant list with other tools on this server.

Read-only. It reads only the tenant file the collector writes (api-data/tenants.json) and its own key
store (api-data/keys.db). It has no Sophos credentials and cannot see billing data or prices.
Started by app.apiserver over HTTPS on the private Docker network.
"""
import json
import logging
import re
import threading
import time
from collections import defaultdict, deque

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import apikeys, config, tenantexport

API_VERSION = "1"
log = logging.getLogger("api")
FIELDS = tuple(f for f in tenantexport.FIELDS if f != "productCodes") + ("billingTypeLabel", "group", "productCodes")
BILLING_TYPES = {"usage": config.LABEL_FLEX, "term": config.LABEL_TERM, "trial": config.LABEL_TRIAL}
TENANT_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
REGION_RE = re.compile(r"^[a-z0-9]{2,8}$")
STALE_HOURS = 48

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


class ApiError(Exception):
    def __init__(self, status, message, headers=None):
        self.status, self.message, self.headers = status, message, headers or {}


def _json(status, body, headers=None):
    h = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    h.update(headers or {})
    return JSONResponse(body, status_code=status, headers=h)


@app.exception_handler(ApiError)
async def _api_error(request, e):
    return _json(e.status, {"error": e.message}, e.headers)


@app.exception_handler(StarletteHTTPException)
async def _http_error(request, e):
    return _json(e.status_code, {"error": "Not found" if e.status_code == 404 else "Request not allowed"})


@app.exception_handler(RequestValidationError)
async def _validation_error(request, e):
    return _json(400, {"error": "Invalid request"})


@app.exception_handler(Exception)
async def _unexpected(request, e):
    log.exception("unexpected error")
    return _json(500, {"error": "Internal error"})


# ------------------------------------------------------------ rate limiting --
class _Window:
    """Counts events per key in the last 60 seconds (in memory; resets on restart)."""

    def __init__(self):
        self.lock, self.events = threading.Lock(), defaultdict(deque)

    def hit(self, key, limit):
        now = time.monotonic()
        with self.lock:
            q = self.events[key]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def count(self, key):
        now = time.monotonic()
        with self.lock:
            q = self.events[key]
            while q and now - q[0] > 60:
                q.popleft()
            return len(q)


_requests, _failures = _Window(), _Window()
FAILED_AUTH_PER_MINUTE = 10


def _client_ip(request):
    return request.client.host if request.client else "unknown"


def _authenticate(request):
    ip = _client_ip(request)
    if _failures.count(ip) >= FAILED_AUTH_PER_MINUTE:
        raise ApiError(429, "Too many failed attempts; try again in a minute", {"Retry-After": "60"})
    auth = request.headers.get("authorization", "")
    scheme, _, key = auth.partition(" ")
    client = apikeys.verify(key.strip(), ip) if scheme.lower() == "bearer" else None
    if not client:
        _failures.hit(ip, 10 ** 6)
        log.warning("api auth failed ip=%s path=%s", ip, request.url.path)
        raise ApiError(401, "Missing, invalid, expired or revoked API key", {"WWW-Authenticate": "Bearer"})
    if not _requests.hit(client, config.API_RATE_LIMIT_PER_MINUTE):
        raise ApiError(429, "Rate limit reached; try again in a minute", {"Retry-After": "60"})
    return client, ip


# ------------------------------------------------------------- tenant data --
_cache = {"mtime": None, "data": None}
_cache_lock = threading.Lock()


def _load():
    path = tenantexport.export_path()
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        raise ApiError(503, "No tenant data yet; the console has not finished a collection")
    with _cache_lock:
        if _cache["mtime"] != mtime:
            with open(path) as f:
                _cache["data"], _cache["mtime"] = json.load(f), mtime
        return _cache["data"]


def _group(t):
    name = (t.get("displayName") or "").lower()
    return next((p for p in config.GROUP_PREFIXES if name.startswith(p.lower())), None)


def _shape(t, fields):
    full = dict(t)
    full["billingTypeLabel"] = BILLING_TYPES.get(t.get("billingType"), t.get("billingType"))
    full["group"] = _group(t)
    # productCodes is left out (never null) when the export doesn't have it yet: see tenantexport._codes
    codes = t.get("productCodes")
    if not (isinstance(codes, list) and all(isinstance(c, str) for c in codes)):
        full.pop("productCodes", None)
    return {k: full.get(k) for k in fields if k != "productCodes" or k in full}


def _meta(data):
    import datetime as dt
    last_ok = data.get("lastSuccessfulCollection")
    stale = True
    if last_ok:
        try:
            when = dt.datetime.fromisoformat(last_ok)
            if when.tzinfo is not None:  # tolerate timestamps written with an offset
                when = when.astimezone().replace(tzinfo=None)
            age = dt.datetime.now() - when
            stale = age.total_seconds() > STALE_HOURS * 3600
        except ValueError:
            pass
    return {"lastCollection": data.get("lastCollection"), "lastSuccessfulCollection": last_ok, "stale": stale}


def _fields_param(value):
    if not value:
        return FIELDS
    want = [f.strip() for f in value.split(",") if f.strip()]
    bad = [f for f in want if f not in FIELDS]
    if bad or len(want) > len(FIELDS):
        raise ApiError(400, "Unknown field requested. Allowed: " + ", ".join(FIELDS))
    return tuple(dict.fromkeys(["id"] + want))


def _log(client, ip, request, status, rows):
    log.info("api client=%s ip=%s %s %s status=%s rows=%s", client, ip, request.method, request.url.path, status, rows)


# --------------------------------------------------------------- endpoints --
@app.get("/api/v1/status")
def status(request: Request):
    client, ip = _authenticate(request)
    data = _load()
    ts = data.get("tenants", [])
    body = {"apiVersion": API_VERSION, **_meta(data),
            "tenants": {"total": len(ts), "active": sum(1 for t in ts if t.get("active")),
                        "inactive": sum(1 for t in ts if not t.get("active")),
                        "unreadable": sum(1 for t in ts if t.get("active") and t.get("readable") is False)}}
    _log(client, ip, request, 200, 0)
    return _json(200, body)


@app.get("/api/v1/tenants")
def list_tenants(request: Request, billingType: str | None = None, region: str | None = None,
                 group: str | None = None, include: str | None = None, fields: str | None = None):
    client, ip = _authenticate(request)
    if billingType is not None and billingType not in BILLING_TYPES:
        raise ApiError(400, "billingType must be usage, term or trial")
    if region is not None and not REGION_RE.match(region):
        raise ApiError(400, "region must be a Sophos region code such as us03")
    if group is not None and len(group) > 64:
        raise ApiError(400, "group is too long")
    if include not in (None, "inactive"):
        raise ApiError(400, "include must be inactive")
    cols = _fields_param(fields)
    data = _load()
    out = []
    for t in data.get("tenants", []):
        if not t.get("active") and include != "inactive":
            continue
        if billingType and t.get("billingType") != billingType:
            continue
        if region and (t.get("dataRegion") or "").lower() != region:
            continue
        if group is not None and (_group(t) or "").lower() != group.lower():
            continue
        out.append(_shape(t, cols))
    _log(client, ip, request, 200, len(out))
    return _json(200, {"apiVersion": API_VERSION, **_meta(data), "count": len(out), "tenants": out})


@app.get("/api/v1/tenants/{tenant_id}")
def get_tenant(tenant_id: str, request: Request, fields: str | None = None):
    client, ip = _authenticate(request)
    if not TENANT_ID_RE.match(tenant_id):
        raise ApiError(400, "Invalid tenant ID")
    cols = _fields_param(fields)
    data = _load()
    t = next((x for x in data.get("tenants", []) if x.get("id") == tenant_id), None)
    if t is None:
        _log(client, ip, request, 404, 0)
        raise ApiError(404, "Tenant not found")
    _log(client, ip, request, 200, 1)
    return _json(200, {"apiVersion": API_VERSION, **_meta(data), "tenant": _shape(t, cols)})
