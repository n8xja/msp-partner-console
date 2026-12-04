#!/usr/bin/env python3
"""Checks that mock_server.py answers exactly like the real Tenant API.

Run from the project folder after changing app/api.py or the mock (needs the console's Python
packages: fastapi, httpx):   python3 examples/tenant-api/check_mock_matches_api.py
"""
import datetime as dt
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["GROUP_PREFIXES"] = "Contoso Group"
os.environ["API_RATE_LIMIT_PER_MINUTE"] = "100000"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from fastapi.testclient import TestClient  # noqa: E402

from app import apikeys, config  # noqa: E402
import mock_server  # noqa: E402

data = json.loads((HERE / "sample-tenants.json").read_text())
data["lastSuccessfulCollection"] = (dt.datetime.now() - dt.timedelta(hours=2)).replace(microsecond=0).isoformat()
config.API_DIR.mkdir(parents=True, exist_ok=True)
key = apikeys.add("parity-check")

from app.api import app  # noqa: E402

real = TestClient(app)


def start_mock(d):
    """Serve d from both the real API (through its tenant file) and a fresh mock; returns the mock."""
    path = config.API_DIR / "tenants.json"
    path.write_text(json.dumps(d))
    os.utime(path, (time.time() + len(SERVERS), time.time() + len(SERVERS)))  # new mtime, so the API reloads
    s = mock_server.ThreadingHTTPServer(("127.0.0.1", 0), mock_server.make_handler(d, key, ["Contoso Group"]))
    s.RequestHandlerClass.log_message = lambda *a: None
    threading.Thread(target=s.serve_forever, daemon=True).start()
    SERVERS.append(s)
    return s


SERVERS = []
srv = start_mock(data)


def mock_get(path, headers):
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    req = urllib.request.Request(base + path, headers=headers)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


AUTH = {"Authorization": f"Bearer {key}"}
CASES = [
    ("/api/v1/status", AUTH), ("/api/v1/tenants", AUTH), ("/api/v1/tenants?include=inactive", AUTH),
    ("/api/v1/tenants?billingType=usage", AUTH), ("/api/v1/tenants?billingType=term", AUTH),
    ("/api/v1/tenants?billingType=bogus", AUTH), ("/api/v1/tenants?region=us01", AUTH),
    ("/api/v1/tenants?region=US-01", AUTH), ("/api/v1/tenants?group=contoso%20group", AUTH),
    ("/api/v1/tenants?group=nope", AUTH), ("/api/v1/tenants?include=all", AUTH),
    ("/api/v1/tenants?fields=name,group", AUTH), ("/api/v1/tenants?fields=price", AUTH),
    ("/api/v1/tenants?billingType=usage&region=us03&include=inactive&fields=displayName,active", AUTH),
    ("/api/v1/tenants/0b1e6a52-7d1c-4c55-9a0e-1f0a3c2b9d07", AUTH),
    ("/api/v1/tenants/0b1e6a52-7d1c-4c55-9a0e-1f0a3c2b9d06?fields=readable", AUTH),
    ("/api/v1/tenants/00000000-0000-0000-0000-000000000000", AUTH), ("/api/v1/tenants/bad!id", AUTH),
    ("/api/v1/tenants", {}), ("/api/v1/tenants", {"Authorization": "Bearer mpc_wrong"}),
    ("/api/v1/status", {"Authorization": f"Basic {key}"}), ("/api/v1/nothing", AUTH),
    ("/api/v1/tenants?fields=productCodes", AUTH), ("/api/v1/tenants?include=inactive&fields=productCodes", AUTH),
    ("/api/v1/tenants/0b1e6a52-7d1c-4c55-9a0e-1f0a3c2b9d01?fields=productCodes,billingType", AUTH),
    ("/api/v1/tenants?fields=productCodes,prices", AUTH),
]
# A console that hasn't collected since it was updated: productCodes is left out, never null
OLD_DATA = json.loads(json.dumps(data))
for t in OLD_DATA["tenants"]:
    t.pop("productCodes", None)
OLD_CASES = [("/api/v1/tenants", AUTH), ("/api/v1/tenants?fields=productCodes", AUTH),
             ("/api/v1/tenants/0b1e6a52-7d1c-4c55-9a0e-1f0a3c2b9d01", AUTH)]
# Mixed: some tenants with codes, one without, an inactive one without, and a damaged value
MIXED_DATA = json.loads(json.dumps(data))
MIXED_DATA["tenants"][0].pop("productCodes", None)
MIXED_DATA["tenants"][6].pop("productCodes", None)
MIXED_DATA["tenants"][1]["productCodes"] = None
MIXED_CASES = [("/api/v1/tenants?include=inactive", AUTH), ("/api/v1/tenants?fields=productCodes,active", AUTH),
               ("/api/v1/tenants/0b1e6a52-7d1c-4c55-9a0e-1f0a3c2b9d02?fields=productCodes", AUTH)]

bad = total = 0
for d, cases in ((data, CASES), (OLD_DATA, OLD_CASES), (MIXED_DATA, MIXED_CASES)):
    if d is not data:
        srv = start_mock(d)
    for path, headers in cases:
        total += 1
        r = real.get(path, headers=headers)
        want = (r.status_code, r.json())
        got = mock_get(path, headers)
        if want != got:
            bad += 1
            print(f"DIFFERENT  {path}\n  real: {want}\n  mock: {got}")
for s in SERVERS:
    s.shutdown()
import shutil  # noqa: E402
shutil.rmtree(os.environ["DATA_DIR"], ignore_errors=True)
print(f"{total - bad} of {total} requests answered the same." + ("" if bad else " Mock matches the API."))
sys.exit(1 if bad else 0)
