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
(config.API_DIR / "tenants.json").write_text(json.dumps(data))
key = apikeys.add("parity-check")

from app.api import app  # noqa: E402

real = TestClient(app)
srv = mock_server.ThreadingHTTPServer(("127.0.0.1", 0), mock_server.make_handler(data, key, ["Contoso Group"]))
srv.RequestHandlerClass.log_message = lambda *a: None
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"


def mock_get(path, headers):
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
]
bad = 0
for path, headers in CASES:
    r = real.get(path, headers=headers)
    want = (r.status_code, r.json())
    got = mock_get(path, headers)
    if want != got:
        bad += 1
        print(f"DIFFERENT  {path}\n  real: {want}\n  mock: {got}")
srv.shutdown()
import shutil  # noqa: E402
shutil.rmtree(os.environ["DATA_DIR"], ignore_errors=True)
print(f"{len(CASES) - bad} of {len(CASES)} requests answered the same." + ("" if bad else " Mock matches the API."))
sys.exit(1 if bad else 0)
