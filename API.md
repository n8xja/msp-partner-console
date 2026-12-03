# Tenant API

The Tenant API lets **other tools running in Docker on the same server** read the console's list of Sophos Central customer tenants, so they don't each have to call Sophos for it.

- **Read-only.** It can't change anything, in the console or in Sophos.
- **Private.** It's reachable only from containers you attach to a private Docker network. It has no port on the server and isn't on your office network.
- **HTTPS with its own certificate,** created on first start and unique to your server.
- **One key per tool,** each with an expiry date, and revocable at any time.
- **Off until you turn it on.**

It shares only these facts about each tenant: ID, name, display name, billing type, data region, API host, group, whether it's active and readable, and when it was first and last seen. It never shares prices, billing, license or firewall data, or any Sophos credential. The API container can't even read them.

---

## Part 1: For the person running the console

### Turn the API on

1. Open the settings file:
   ```
   cd ~/msp-partner-console
   nano .env
   ```
2. Add this line, or change it if it's already there:
   ```
   TENANT_API_ENABLED=true
   ```
   Save with **Ctrl+O**, **Enter**, then **Ctrl+X**.
3. Restart:
   ```
   bash start.sh
   ```
   You'll see a line saying the Tenant API is on.

On first start the API creates its certificate in the `api-certs` folder. The file other tools need is `api-certs/api-ca.crt`. It's a public certificate and contains no secret.

### Give a tool a key

Each tool gets its own key. Use a short name that says what the tool is, for example `billing-reports`:

```
bash add-api-client.sh add billing-reports
```

The key is shown **once**. It looks like `mpc_` followed by about 43 letters and numbers. Copy it straight into that tool's settings; it can't be shown again. If it's lost, rotate it (below).

Keys last **365 days** (`API_KEY_LIFETIME_DAYS`). To choose a different lifetime for one key, add `--days`, for example `--days 90`.

### See, replace or stop keys

| What you want | Command |
|---|---|
| List every tool, its expiry and when it last used the API | `bash add-api-client.sh list` |
| Replace a key that's about to expire | `bash add-api-client.sh rotate billing-reports` |
| Replace a key that was exposed | `bash add-api-client.sh revoke billing-reports`, then `bash add-api-client.sh add billing-reports` |
| Stop a tool immediately | `bash add-api-client.sh revoke billing-reports` |

- **Rotate** gives a new key, and the old one keeps working for **7 days** (`API_KEY_OVERLAP_DAYS`) so you have time to update the tool. If a key was exposed, use **revoke** first, then **add** a new key, so the old one stops at once.
- The dashboard's **API clients** page shows the same list, warns when a key expires within 30 days, and has a **Revoke** button.

### Turn the API off

Set `TENANT_API_ENABLED=false` in `.env` and run `bash start.sh`. The API container stops. Keys are kept, so turning it back on restores access.

---

## Part 2: For whoever builds a tool that uses it

### What you need from the console's administrator

1. The **API key** for your tool.
2. The location of the console folder on the server (usually `/home/<user>/msp-partner-console`), so you can mount the certificate.

### Connect your container

Add the private network and the certificate to your tool's `docker-compose.yml`:

```yaml
services:
  my-tool:
    # ... your existing settings ...
    environment:
      TENANT_API_URL: https://partner-console-api:8443
      TENANT_API_KEY: ${TENANT_API_KEY}        # put the key in your own .env, never in git
      TENANT_API_CA: /certs/api-ca.crt
    volumes:
      - /home/<user>/msp-partner-console/api-certs/api-ca.crt:/certs/api-ca.crt:ro,z
    networks:
      - default
      - partner-api

networks:
  partner-api:
    external: true
```

- `partner-api` is the network's name. If the console's `.env` sets `TENANT_API_NETWORK` to something else, use that name.
- `partner-console-api` is the API's address on that network. If the console's `.env` sets `TENANT_API_HOSTNAME`, use that.
- The network is *internal*: containers on it can't reach the internet through it. Keep your tool's `default` network if it needs the internet.
- The `:ro,z` mount is read-only and works with SELinux on Rocky Linux.
- **Containers on `partner-api` can reach each other,** not just the API. Only attach tools you trust, and don't run other services on that network that listen without their own authentication.

### Trust the certificate (don't switch checking off)

The API uses a certificate made by the console's own small certificate authority, which is "self-signed" from your tool's point of view. **Trust that file. Don't turn certificate checking off.** With checking off, any container on the network could pretend to be the API and collect your key.

Trust it **in your tool's own request settings** (the first rows below), not by adding it to the whole container's trusted certificates, wherever you can. The certificate authority is limited to the API's name, so trusting it can't be used to impersonate any other website, but keeping the trust narrow is still the better habit.

| Language or tool | How to trust it |
|---|---|
| curl | `--cacert /certs/api-ca.crt` |
| Python requests | `requests.get(url, headers=..., verify="/certs/api-ca.crt")` |
| Python httpx | `httpx.Client(verify="/certs/api-ca.crt")` |
| Node.js | `NODE_EXTRA_CA_CERTS=/certs/api-ca.crt` |
| Tools with no setting for it | As a last resort, add `api-ca.crt` to the container's trusted certificates (for example `update-ca-certificates` on Debian/Ubuntu images) |

If the administrator later replaces the certificate with one from your organization's own CA, point at that CA's certificate instead. Nothing else changes.

### Send the key

Every request needs this header:

```
Authorization: Bearer mpc_your_key_here
```

Keep the key in an environment variable or secrets file, never in your code or in git.

---

## Endpoints

All responses are JSON. All dates and times are in the server's time zone; dates are `YYYY-MM-DD`.

### `GET /api/v1/status`

Checks your key and tells you how fresh the data is.

```json
{
  "apiVersion": "1",
  "lastCollection": {"startedAt": "2026-12-03T06:00:02", "finishedAt": "2026-12-03T06:11:40", "status": "ok"},
  "lastSuccessfulCollection": "2026-12-03T06:11:40",
  "stale": false,
  "tenants": {"total": 214, "active": 209, "inactive": 5, "unreadable": 2}
}
```

- The console collects once a day. **`stale` is true** when there's been no successful collection for 48 hours; your tool should warn rather than act on old data.
- `lastCollection.status` is `ok` or `failed`.

### `GET /api/v1/tenants`

Lists tenants. By default it returns only **active** tenants.

| Option | Example | Meaning |
|---|---|---|
| `billingType` | `?billingType=usage` | `usage` (Flex, monthly), `term` or `trial` |
| `region` | `?region=us03` | Sophos data region code |
| `group` | `?group=FedComp` | Tenants in that group (not case-sensitive) |
| `include` | `?include=inactive` | Also return inactive tenants |
| `fields` | `?fields=name,billingType` | Return only these attributes (`id` is always included) |

Options can be combined: `?billingType=usage&region=us03`.

```json
{
  "apiVersion": "1",
  "lastCollection": {"...": "..."},
  "lastSuccessfulCollection": "2026-12-03T06:11:40",
  "stale": false,
  "count": 1,
  "tenants": [
    {
      "id": "6f1c0d0e-1111-2222-3333-444455556666",
      "name": "Example Customer",
      "displayName": "Example Customer Inc",
      "billingType": "usage",
      "billingTypeLabel": "Flex",
      "dataRegion": "us03",
      "apiHost": "https://api-us03.central.sophos.com",
      "group": null,
      "active": true,
      "readable": true,
      "firstSeen": "2025-02-14",
      "lastSeen": "2026-12-03"
    }
  ]
}
```

### `GET /api/v1/tenants/{id}`

One tenant, **active or inactive**, so a tool can look up an ID it stored earlier. The response has the same fields under `"tenant"`. `?fields=` works here too.

---

## The attributes

| Attribute | Meaning |
|---|---|
| `id` | Sophos tenant ID. Use this to store and match tenants, not the name. |
| `name` | The tenant's name in Sophos. |
| `displayName` | The name shown in the console (Sophos "show as" name if set, else the name). |
| `billingType` | `usage` (Flex, billed monthly), `term` or `trial`. |
| `billingTypeLabel` | The console's on-screen word for the billing type, for example "Flex". |
| `dataRegion` | Sophos data region code, for example `us03`. |
| `apiHost` | The Sophos API address for this tenant, for tools that call Sophos themselves. |
| `group` | The console's group for this tenant (from `GROUP_PREFIXES`), or `null`. |
| `active` | `true` if Sophos returned this tenant on the latest successful collection. `false` means Sophos no longer lists it (for example, the customer left). |
| `readable` | `false` if Sophos refused the console access to this tenant on the latest collection (for example, the customer turned off partner access); your tool will probably be refused too. `null` for inactive tenants. |
| `firstSeen` / `lastSeen` | First and most recent dates the console saw the tenant. |

**Tenants are never removed silently.** A tenant Sophos stops returning is marked `active: false` and stays available by ID. The console's administrator may purge long-inactive tenants (by default after 365 days, and never sooner than 30), after which their ID returns `404`.

**What the API doesn't give you:** prices, costs, billing, licenses or firewalls, and no Sophos credentials. If your tool needs to call Sophos for a tenant (for example to read its endpoints), it needs its own Sophos API credential; use `apiHost` and `id` from here.

---

## Errors

Errors are JSON, for example `{"error": "Missing, invalid, expired or revoked API key"}`, and never include internal details.

| Code | Meaning | What to do |
|---|---|---|
| 400 | A bad option value or field name | Check the option names and values in this guide |
| 401 | Key missing, wrong, expired or revoked | Ask the administrator for a new key |
| 404 | No tenant with that ID (perhaps purged), or no such endpoint | Check the ID or address |
| 429 | Too many requests (default 60 a minute per key), or too many failed keys from your container | Wait for the number of seconds in the `Retry-After` header |
| 503 | The console hasn't completed a data collection yet | Try again later |
| 500 | Something unexpected went wrong | Try again; tell the administrator if it continues |

Your tool should cache the list and refresh it a few times a day at most. The data changes only once a day.

---

## Examples

### curl (from inside a container on the network)

```
curl --cacert /certs/api-ca.crt \
     -H "Authorization: Bearer $TENANT_API_KEY" \
     "https://partner-console-api:8443/api/v1/tenants?billingType=usage"
```

### Python

```python
import os
import requests

URL = os.environ.get("TENANT_API_URL", "https://partner-console-api:8443")
KEY = os.environ["TENANT_API_KEY"]
CA = os.environ.get("TENANT_API_CA", "/certs/api-ca.crt")

def get(path, **params):
    r = requests.get(f"{URL}{path}", params=params, timeout=15,
                     headers={"Authorization": f"Bearer {KEY}"}, verify=CA)
    r.raise_for_status()
    return r.json()

status = get("/api/v1/status")
if status["stale"]:
    print("Warning: the tenant list is more than 48 hours old")

for t in get("/api/v1/tenants", billingType="usage")["tenants"]:
    print(t["id"], t["displayName"], t["dataRegion"], "readable" if t["readable"] else "NOT readable")
```

### Test from the server, without writing a tool

This runs curl in a throwaway container on the private network (replace the key):

```
cd ~/msp-partner-console
sudo docker run --rm --network partner-api -v "$PWD/api-certs/api-ca.crt:/ca.crt:ro,z" curlimages/curl \
  -sS --cacert /ca.crt -H "Authorization: Bearer mpc_your_key_here" https://partner-console-api:8443/api/v1/status
```

---

## Troubleshooting

| What you see | Why | Fix |
|---|---|---|
| `Could not resolve host: partner-console-api` | Your container isn't on the `partner-api` network, or the API is off | Add the network as shown above; check `TENANT_API_ENABLED=true` and run `bash status.sh` on the console |
| `network partner-api declared as external, but could not be found` | The API has never been started | Turn it on (Part 1), then start your tool |
| `SSL certificate problem` / `CERTIFICATE_VERIFY_FAILED` | Your tool doesn't trust `api-ca.crt` | Mount the file and point your tool at it (see above). Don't switch checking off |
| `401` right after rotating | The tool still has the old key after the 7-day overlap | Put the new key in the tool's settings |
| `429` | Too many requests or failed keys | Slow down; check the key is correct |
| `stale: true` | The console's daily collection is failing | The console administrator checks the Data status page |

## Security notes

- The API container holds no Sophos credential and can read only the tenant file and its own key store.
- Keys are stored only as a hash and are compared in constant time. Every request is logged with the tool's name, never its key; failed keys are logged with the caller's address.
- A new key is shown from a private one-time file, so it never lands in Docker's logs or the system journal. Every key added, rotated or revoked is recorded in `api-data/audit.log` with who did it.
- The API's certificate authority can vouch only for the API's own name, and is renewed automatically (the server certificate every 397 days).
- The network is internal, so the API itself can't reach the internet.
- See `SECURITY.md` for how to report a security problem.
