"""Turns the stored data into the tables the dashboard shows."""
import datetime as dt
import json
import re
import statistics
from collections import defaultdict

import pandas as pd

from . import config

TYPE = config.TYPE_LABELS


# ---------------------------------------------------------------- helpers --
def tenants(con):
    return {r["id"]: dict(r) for r in con.execute("SELECT * FROM tenants")}


def latest_snapshot(con):
    r = con.execute("SELECT MAX(snap_date) d FROM license_snapshots").fetchone()
    return r["d"]


def latest_fw_snapshot(con):
    r = con.execute("SELECT MAX(snap_date) d FROM fw_licenses").fetchone()
    return r["d"]


def billing_months(con):
    return [r["month"] for r in con.execute("SELECT month FROM billing_months ORDER BY month")]


def customer_name(tn, account_id, fallback):
    t = tn.get(account_id)
    return t["name"] if t else " ".join((fallback or "(unknown)").split())


def customer_type(tn, account_id):
    t = tn.get(account_id)
    return TYPE.get(t["billing_type"], t["billing_type"] or "?") if t else "Not a current tenant"


def fw_base(code):
    return re.sub(r"-USAUSD-.*$", "", code or "").upper()


def fw_is_base(lic, serial, model):
    """The firewall base license (included with every term or Flex firewall).

    Sophos names it after the firewall model. A Flex (usage) license is never treated as the
    base license, and a matching license ID alone is not enough, because subscriptions can
    carry the firewall's serial as their ID too (virtual firewalls especially).
    """
    if lic.get("type") == "usage":
        return False
    if lic.get("perpetual"):
        return True
    prod = lic.get("product") or {}
    name, code = (prod.get("name") or "").strip(), (prod.get("code") or "").strip()
    m = (model or "").split("_")[0].strip().upper()
    if m and name.upper() == m:
        return True
    return bool(re.search(r"\bbase\b", f"{name} {code}", re.I))


def fw_lic_name(lic):
    prod = lic.get("product") or {}
    return re.sub(r" - (MSP|USAUSD).*$", "", prod.get("name") or prod.get("code") or "Subscription").strip()


def short_product(d):
    d = re.sub(r" - (MSP|USAUSD).*$", "", d or "")
    for a, b in [("Sophos ", ""), ("SF SW/Virtual ", "Virtual FW "), (" - UP TO ", " "), (" & UNL RAM", ""),
                 ("Standard Protection", "Std"), ("Xstream Protection", "Xstream"),
                 ("Appliance as Service", "appliance"), (" for Email MSP Monthly", "")]:
        d = d.replace(a, b)
    return d.strip()


def product_line(desc, group):
    if group == "Device":
        return "Firewalls" if re.search(r"XGS|SF SW|SG |XG ", desc or "") else "Switches & APs"
    if "Email" in desc or "DMARC" in desc:
        return "Email"
    if "MDR" in desc:
        return "MDR"
    if "XDR" in desc or "EDR" in desc:
        return "XDR / EDR"
    return "Endpoint & other"


def firewall_serials(con, snap):
    s = {r["serial"] for r in con.execute("SELECT serial FROM fw_licenses WHERE snap_date=?", (snap,))}
    s |= {r["serial"] for r in con.execute("SELECT serial FROM fw_inventory WHERE snap_date=?", (snap,))}
    return s


# ------------------------------------------------------------ Flex changes --
def flex_changes(con):
    """Last usage report vs. what is live today. Returns (DataFrame, info dict)."""
    months = billing_months(con)
    snap = latest_snapshot(con)
    fsnap = latest_fw_snapshot(con)
    if not months or not snap:
        return pd.DataFrame(), {}
    month = months[-1]
    tn = tenants(con)
    flex_ids = {i for i, t in tn.items() if t["billing_type"] == "usage"}
    fw_serials = firewall_serials(con, fsnap) if fsnap else set()
    lic_codes = {r["product_code"] for r in con.execute(
        "SELECT DISTINCT product_code FROM license_snapshots WHERE snap_date=?", (snap,))}

    lines = [dict(r) for r in con.execute("SELECT * FROM billing_lines WHERE month=?", (month,))]
    rows = []

    # --- users / servers / other per-tenant products (Flex tenants)
    billed, price, prices_by_code, bdesc = defaultdict(float), {}, defaultdict(list), {}
    for l in lines:
        if l["serial"] in fw_serials or l["product_code"] not in lic_codes or l["account_id"] not in flex_ids:
            continue
        k = (l["account_id"], l["product_code"])
        billed[k] += l["quantity"]
        price[k] = l["unit_price"]
        prices_by_code[l["product_code"]].append(l["unit_price"])
        bdesc[l["product_code"]] = l["product_description"]
    live, pname = {}, {}
    for r in con.execute("SELECT * FROM license_snapshots WHERE snap_date=? AND license_type='usage'", (snap,)):
        if r["tenant_id"] in flex_ids:
            live[(r["tenant_id"], r["product_code"])] = r["count"] or 0
            pname[r["product_code"]] = r["product_name"]
    for k in set(billed) | {k for k, v in live.items() if v > 0}:
        bq, lq = billed.get(k, 0), live.get(k, 0)
        tid, code = k
        note = ""
        if config.one_per_tenant(pname.get(code), bdesc.get(code)):
            # Billed as one license per tenant however many devices use it
            note = f"Billed once per tenant ({lq:g} in use)" if lq > 1 else ""
            lq = 1 if lq > 0 else 0
        if bq == lq:
            continue
        p = price.get(k) or (statistics.median(prices_by_code[code]) if prices_by_code[code] else None)
        rows.append(dict(Customer=customer_name(tn, tid, None), Type=customer_type(tn, tid), Category="Users & servers",
                         Product=" ".join((pname.get(code) or code).split()), Billed=bq, Live=lq,
                         UnitPrice=p, Basis="Customer's price on report" if k in price else
                         ("Estimate (typical price)" if p else "No price found"), Note=note))

    # --- firewalls (matched by serial, whatever the tenant's billing type)
    if fsnap:
        snap_day = dt.date.fromisoformat(fsnap)
        fb, fprice, fpc, fcust = defaultdict(float), {}, defaultdict(list), {}
        for l in lines:
            if l["serial"] not in fw_serials:
                continue
            k = (l["serial"], fw_base(l["product_code"]))
            fb[k] += l["quantity"]
            fprice[k] = l["unit_price"]
            fpc[k[1]].append(l["unit_price"])
            fcust[l["serial"]] = (l["account_id"], l["account_name"])
            pname[k[1]] = short_product(l["product_description"])
        flive, fstale = {}, {}
        inv = {r["serial"]: dict(r) for r in con.execute("SELECT * FROM fw_inventory WHERE snap_date=?", (fsnap,))}
        fwl = {r["serial"]: dict(r) for r in con.execute("SELECT * FROM fw_licenses WHERE snap_date=?", (fsnap,))}
        for s, L in fwl.items():
            recent, last = False, None
            if L["last_seen"]:
                last = dt.datetime.fromisoformat(L["last_seen"].replace("Z", "+00:00")).date()
                recent = (snap_day - last).days <= config.FIREWALL_STALE_DAYS
            for lic in json.loads(L["licenses_json"]):
                if lic.get("type") != "usage":
                    continue
                k = (s, fw_base(lic["product"]["code"]))
                c = ((lic.get("usage") or {}).get("current") or {}).get("count") or 0
                flive[k] = c if recent else 0
                fstale[k] = last
                pname.setdefault(k[1], lic["product"].get("name") or k[1])
        for k in set(fb) | {k for k, v in flive.items() if v > 0}:
            bq, lq = fb.get(k, 0), flive.get(k, 0)
            if bq == lq:
                continue
            s, code = k
            tid = (inv.get(s) or {}).get("tenant_id") or (fwl.get(s) or {}).get("tenant_id")
            acct, aname = fcust.get(s, (None, None))
            p = fprice.get(k) or (statistics.median(fpc[code]) if fpc[code] else None)
            host = (inv.get(s) or {}).get("hostname") or ""
            note = ""
            if lq == 0 and fstale.get(k):
                note = f"Stopped reporting {fstale[k]:%b %d}; may drop off the next bill"
            rows.append(dict(Customer=customer_name(tn, tid or acct, aname), Type=customer_type(tn, tid or acct),
                             Category="Firewall", Product=f"{pname.get(code, code)} | {s}" + (f" ({host})" if host else ""),
                             Billed=bq, Live=lq, UnitPrice=p,
                             Basis="Customer's price on report" if k in fprice else
                             ("Estimate (typical price)" if p else "No price found"), Note=note))

    df = pd.DataFrame(rows)
    if not df.empty:
        df["Change"] = df["Live"] - df["Billed"]
        df["Monthly impact"] = df["Change"] * df["UnitPrice"].fillna(0)
        df = df.sort_values("Monthly impact", key=lambda s: -s.abs()).reset_index(drop=True)
    return df, {"month": month, "snapshot": snap, "fw_snapshot": fsnap}


# ------------------------------------------------------- Firewall checks --
def firewall_exceptions(con):
    snap = latest_fw_snapshot(con)
    months = billing_months(con)
    if not snap:
        return pd.DataFrame(), {}
    today = snap
    tn = tenants(con)
    inv = {r["serial"]: dict(r) for r in con.execute("SELECT * FROM fw_inventory WHERE snap_date=?", (snap,))}
    fwl = {r["serial"]: dict(r) for r in con.execute("SELECT * FROM fw_licenses WHERE snap_date=?", (snap,))}
    billed = defaultdict(list)
    if months:
        for l in con.execute("SELECT * FROM billing_lines WHERE month=?", (months[-1],)):
            if l["serial"] in inv or l["serial"] in fwl:
                billed[l["serial"]].append(dict(l))

    def lic_state(s):
        L0 = fwl.get(s) or {}
        model = L0.get("model") or (inv.get(s) or {}).get("model")
        ls = [l for l in json.loads(L0.get("licenses_json") or "[]") if not fw_is_base(l, s, model)]
        usage = [l for l in ls if l.get("type") == "usage"]
        term = [l for l in ls if l.get("type") == "term" and (l.get("endDate") or "") >= today]
        trial = [l for l in ls if l.get("type") == "trial" and (l.get("endDate") or "") >= today]
        expired = [l for l in ls if l.get("type") == "term" and (l.get("endDate") or "") < today]
        return usage, term, trial, expired

    def lic_summary(usage, term, trial, expired):
        """The firewall's own license type, which is independent of the customer's billing type."""
        parts = []
        if usage:
            parts.append(config.LABEL_FLEX)
        if term:
            parts.append(f"{config.LABEL_TERM} to {max(t['endDate'] for t in term)[:10]}")
        if trial:
            parts.append(f"{config.LABEL_TRIAL} to {max(t['endDate'] for t in trial)[:10]}")
        if not parts and expired:
            parts.append(f"{config.LABEL_TERM}, expired {max(e['endDate'] for e in expired)[:10]}")
        return " + ".join(parts) or "None"

    snap_day = dt.date.fromisoformat(snap)
    rows = []
    for s in set(inv) | set(fwl) | set(billed):
        f, L, B = inv.get(s), fwl.get(s) or {}, billed.get(s, [])
        usage, term, trial, expired = lic_state(s)
        covered = bool(usage or term or trial)
        role = {"primary": "HA primary", "auxiliary": "HA standby"}.get((f or {}).get("cluster_status"), "Standalone") if f else "—"
        peers = json.loads((f or {}).get("cluster_peers") or "[]")
        peer_cov = any(any(lic_state(p)[:3]) for p in peers)
        tid = (f or {}).get("tenant_id") or L.get("tenant_id")
        acct = B[0]["account_id"] if B else None
        cust = customer_name(tn, tid or acct, B[0]["account_name"] if B else "(unassigned)")
        ctype = customer_type(tn, tid) if tid in tn else ("Billed, not in Central" if B else "Unassigned")
        cost = sum(b["quantity"] * b["unit_price"] for b in B)
        last = None
        if L.get("last_seen"):
            last = dt.datetime.fromisoformat(L["last_seen"].replace("Z", "+00:00")).date()
        stale = last is None or (snap_day - last).days > config.FIREWALL_STALE_DAYS
        connected = None if not f else bool(f["connected"])
        issue = action = None
        prio = 9
        if usage and term:
            prio, issue = 1, "Paying twice"
            action = f"Flex subscription active while a term license runs to {max(t['endDate'] for t in term)}. Drop the Flex subscription."
        elif B and connected is False:
            prio, issue = 2, "Billed while offline"
            action = "Billed but not connected to Central." + (" This is the HA standby unit carrying the pair's subscription." if role == "HA standby" else " Bring it back online or cancel.")
        elif f and connected and not covered and not (role == "HA standby" and peer_cov):
            prio = 3 if ctype == config.LABEL_FLEX else 4
            issue = "No protection"
            if expired:
                action = f"Term subscription expired {max(e['endDate'] for e in expired)}. Renew, move to Flex, or retire."
            elif role == "HA primary":
                action = "HA primary with no subscription. Check which unit of the pair carries the license."
            else:
                action = "Connected but has no security subscription. Add Flex protection (it will then bill) and charge the customer."
            if prio == 4:
                action = f"Monitor only (not a {config.LABEL_FLEX} customer). " + action
        elif usage and not B and stale:
            prio, issue = 5, "Stale Flex subscription"
            action = f"Flex subscription on a unit last seen {last or 'never'}. Not billing now but will if it comes back online. Clean up if retired."
        elif usage and not B:
            prio, issue = 3, "New Flex subscription"
            action = "Has a Flex subscription but was not on the last report. It should appear on the next bill; charge the customer."
        elif B and not f:
            prio, issue = 6, "Billed, not managed in Central"
            action = "Licensed and reporting, but not registered for Central management."
        if issue:
            rows.append({"Priority": prio, "Issue": issue, "Customer": cust, "Customer type": ctype,
                         "Hostname": (f or {}).get("hostname") or "", "Model": ((L.get("model") or (f or {}).get("model") or "").split("_")[0]),
                         "Serial": s, "Firewall license": lic_summary(usage, term, trial, expired),
                         "Billed for": "; ".join(dict.fromkeys(short_product(b["product_description"]) for b in B)),
                         "HA role": role, "Connected": {True: "Yes", False: "No", None: "—"}[connected],
                         "Last seen": str(last or ""), "Billed ($/mo)": round(cost, 2), "What to do": action})
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(["Priority", "Customer", "Hostname"]).reset_index(drop=True)
    total = 0.0
    if months:
        total = sum(sum(b["quantity"] * b["unit_price"] for b in v) for v in billed.values())
    return df, {"snapshot": snap, "month": months[-1] if months else None, "firewall_billing": total}


# ------------------------------------------------------ Firewall renewals --
def renewal_band(days, window=None):
    w = window or config.FIREWALL_RENEWAL_WINDOW_DAYS
    if days < 0:
        return "Expired"
    if days <= 30:
        return "Due within 30 days"
    if days <= 60:
        return "Due in 31-60 days"
    if days <= w:
        return f"Due in 61-{w} days" if w > 60 else "Later"
    return "Later"


def firewall_renewals(con):
    """One row per firewall (one per HA pair) with term subscriptions, showing the earliest
    upcoming end date. Base licenses are ignored. Firewalls that stopped reporting more than
    FIREWALL_STALE_DAYS ago, whose last term subscription ended more than
    FIREWALL_EXPIRED_HIDE_DAYS ago, or that moved to Flex after their term ran out, are left off."""
    snap = latest_fw_snapshot(con)
    if not snap:
        return pd.DataFrame(), {}
    snap_day = dt.date.fromisoformat(snap)
    tn = tenants(con)
    inv = {r["serial"]: dict(r) for r in con.execute("SELECT * FROM fw_inventory WHERE snap_date=?", (snap,))}
    fwl = {r["serial"]: dict(r) for r in con.execute("SELECT * FROM fw_licenses WHERE snap_date=?", (snap,))}
    stats = {"snapshot": snap, "base_names": set(), "hidden_offline": 0, "hidden_old": 0, "hidden_flex": 0}

    def day(v):
        try:
            return dt.date.fromisoformat((v or "")[:10])
        except ValueError:
            return None

    # Licenses per serial, split into term subscriptions and active Flex (usage) ones
    term, flex, last_seen = {}, {}, {}
    for s in set(fwl) | set(inv):
        L = fwl.get(s) or {}
        model = L.get("model") or (inv.get(s) or {}).get("model")
        subs, usage = [], False
        for lic in json.loads(L.get("licenses_json") or "[]"):
            if fw_is_base(lic, s, model):
                stats["base_names"].add((lic.get("product") or {}).get("name") or (lic.get("product") or {}).get("code") or "?")
                continue
            if lic.get("type") == "usage":
                usage = True
            elif lic.get("type") == "term" and day(lic.get("endDate")):
                subs.append((day(lic["endDate"]), fw_lic_name(lic)))
        term[s], flex[s] = subs, usage
        ls = L.get("last_seen")
        last_seen[s] = dt.datetime.fromisoformat(ls.replace("Z", "+00:00")).date() if ls else None

    # Group HA pairs so each pair is one row
    groups, seen = [], set()
    for s in sorted(term):
        if s in seen:
            continue
        g = [s] + [p for p in json.loads((inv.get(s) or {}).get("cluster_peers") or "[]") if p and p != s]
        g = [x for x in dict.fromkeys(g)]
        seen.update(g)
        groups.append(g)

    rows = []
    for g in groups:
        subs = [x for s in g for x in term.get(s, [])]
        if not subs:
            continue
        seen_days = [last_seen.get(s) for s in g if last_seen.get(s)]
        last = max(seen_days) if seen_days else None
        if last is None or (snap_day - last).days > config.FIREWALL_STALE_DAYS:
            stats["hidden_offline"] += 1
            continue
        active = sorted(x for x in subs if x[0] >= snap_day)
        if active:
            end, name = active[0]
            others = active[1:]
        else:
            end, name = max(subs)
            others = []
            if (snap_day - end).days > config.FIREWALL_EXPIRED_HIDE_DAYS:
                stats["hidden_old"] += 1
                continue
            if any(flex.get(s) for s in g):
                stats["hidden_flex"] += 1
                continue
        days = (end - snap_day).days
        primary = next((s for s in g if (inv.get(s) or {}).get("cluster_status") == "primary"), g[0])
        f = inv.get(primary) or {}
        tid = f.get("tenant_id") or next((fwl[s]["tenant_id"] for s in g if s in fwl and fwl[s].get("tenant_id")), None)
        model = ((fwl.get(primary) or {}).get("model") or f.get("model") or "").split("_")[0]
        is_ha = len(g) > 1 and any(s in inv for s in g[1:])
        others_txt = "; ".join(f"{n} ({e:%Y-%m-%d})" for e, n in dict.fromkeys(others))
        note = ""
        if active and any(flex.get(s) for s in g):
            note = f"Also has a {config.LABEL_FLEX} subscription; see Paying twice on the checks tab."
        rows.append({
            "Status": renewal_band(days),
            "Customer": customer_name(tn, tid, "(unassigned)"),
            "Customer type": customer_type(tn, tid) if tid in tn else "Unassigned",
            "Hostname": f.get("hostname") or "",
            "Model": model,
            "Serial": " + ".join(g) if is_ha else g[0],
            "HA": "HA pair" if is_ha else "",
            "Ends": end.isoformat(),
            "Days left": days,
            "Subscription": name,
            "Other subscriptions": others_txt,
            "Connected": {True: "Yes", False: "No"}.get(bool(f["connected"]) if f else None, "—"),
            "Last seen": str(last),
            "Note": note,
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(["Days left", "Customer", "Hostname"]).reset_index(drop=True)
    stats["base_names"] = sorted(stats["base_names"])
    return df, stats


# ------------------------------------------------------- License renewals --
FIREWALL_PRODUCT = re.compile(r"firewall|\bxgs?\b|\bsfv|\bxstream|network protection|web server protection|"
                              r"\bsd-?red\b|\bred ?\d|wireless protection", re.I)


def _day(v):
    try:
        return dt.date.fromisoformat((v or "")[:10])
    except ValueError:
        return None


def license_renewals(con):
    """Term licenses other than firewalls: one row per customer per product, showing the end date
    of the license that ends first, the quantity licensed and the number in use. A renewed license
    replaces the expired one. Products whose last term license ended more than
    LICENSE_EXPIRED_HIDE_DAYS ago, or whose customer is now billed monthly (Flex), are left off."""
    row = con.execute("SELECT MAX(snap_date) d FROM tenant_license_items").fetchone()
    snap = row["d"] if row else None
    if not snap:
        return pd.DataFrame(), {}
    snap_day = dt.date.fromisoformat(snap)
    w, hide = config.LICENSE_RENEWAL_WINDOW_DAYS, config.LICENSE_EXPIRED_HIDE_DAYS
    tn = tenants(con)
    fw_serials = {r["serial"] for r in con.execute(
        "SELECT serial FROM fw_licenses UNION SELECT serial FROM fw_inventory")}
    stats = {"snapshot": snap, "firewall_products": set(), "hidden_old": 0, "hidden_flex": 0,
             "flex_skipped": 0, "no_date": 0}
    rows = []
    for t in con.execute("SELECT tenant_id, licenses_json FROM tenant_license_items WHERE snap_date=?", (snap,)):
        tid = t["tenant_id"]
        by_product = defaultdict(list)
        for lic in json.loads(t["licenses_json"] or "[]"):
            prod = lic.get("product") or {}
            name = " ".join((prod.get("name") or prod.get("code") or "Unknown product").split())
            if lic.get("type") != "term":
                stats["flex_skipped"] += lic.get("type") == "usage"
                continue
            if (str(lic.get("licenseIdentifier") or "").upper() in fw_serials
                    or FIREWALL_PRODUCT.search(f"{name} {prod.get('code') or ''}")):
                stats["firewall_products"].add(name)
                continue
            end = _day(lic.get("endDate"))
            if not end:
                stats["no_date"] += 1
                continue
            qty = "Unlimited" if lic.get("unlimited") else lic.get("quantity")
            used = ((lic.get("usage") or {}).get("current") or {}).get("count")
            by_product[prod.get("code") or name].append((end, name, qty, used))
        for items in by_product.values():
            active = sorted((x for x in items if x[0] >= snap_day), key=lambda x: x[0])
            note = ""
            if active:
                end, name, qty, _ = active[0]
                later = active[1:]
                if later:
                    note = "Also: " + "; ".join(f"{q if q is not None else '?'} to {e:%Y-%m-%d}" for e, _, q, _ in later)
                used_vals = [u for _, _, _, u in active if u is not None]
            else:
                end, name, qty, u = max(items, key=lambda x: x[0])
                if (snap_day - end).days > hide:
                    stats["hidden_old"] += 1
                    continue
                if (tn.get(tid) or {}).get("billing_type") == "usage":
                    stats["hidden_flex"] += 1
                    continue
                used_vals = [u] if u is not None else []
            days = (end - snap_day).days
            rows.append({
                "Status": renewal_band(days, w),
                "Customer": customer_name(tn, tid, "(unknown tenant)"),
                "Customer type": customer_type(tn, tid) if tid in tn else "Unknown",
                "Product": name,
                "Ends": end.isoformat(),
                "Days left": days,
                "Licensed": qty if isinstance(qty, str) else (str(int(qty)) if qty is not None else ""),
                "In use": max(used_vals) if used_vals else None,
                "Note": note,
            })
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(["Days left", "Customer", "Product"]).reset_index(drop=True)
        df["In use"] = df["In use"].astype("Int64")
    stats["firewall_products"] = sorted(stats["firewall_products"])
    return df, stats


# ------------------------------------------------------------------ Trends --
def trends(con, n_months):
    months = billing_months(con)[-n_months:]
    if not months:
        return None
    tn = tenants(con)
    q = "SELECT * FROM billing_lines WHERE month IN (%s)" % ",".join("?" * len(months))
    lines = [dict(r) for r in con.execute(q, months)]
    df = pd.DataFrame(lines)
    df["Cost"] = df["quantity"] * df["unit_price"]
    df["Customer"] = [customer_name(tn, a, n) for a, n in zip(df["account_id"], df["account_name"])]
    df["Type"] = [customer_type(tn, a) for a in df["account_id"]]
    df["Product line"] = [product_line(d, g) for d, g in zip(df["product_description"], df["product_group"])]
    df["Product"] = df["product_description"].map(short_product)

    by_line = df.pivot_table(index="Product line", columns="month", values="Cost", aggfunc="sum", fill_value=0)
    by_line.loc["Total"] = by_line.sum()

    first, last = months[0], months[-1]
    cust = df.pivot_table(index=["Customer", "Type"], columns="month", values="Cost", aggfunc="sum", fill_value=0)
    prod = df.pivot_table(index=["Customer", "Product"], columns="month", values="Cost", aggfunc="sum", fill_value=0)
    notes = {}
    for (c, t), row in cust.iterrows():
        P = {p: (v[first], v[last]) for (cc, p), v in prod.loc[[c]].iterrows() if abs(v[last] - v[first]) >= 0.005} if c in prod.index.get_level_values(0) else {}
        parts = []
        for old, new in config.PRODUCT_MOVES:
            if old in P and new in P and P[old][1] == 0 and P[new][0] == 0 and row[first] > 0:
                d = P[new][1] - P[old][0]
                parts.append(f"Moved {old} → {new}" + (f" ({'+' if d > 0 else '−'}${abs(d):,.2f})" if abs(d) >= 0.005 else " (same cost)"))
                P.pop(old), P.pop(new)
        for p, (a, b) in sorted(P.items(), key=lambda x: -abs(x[1][1] - x[1][0]))[:3]:
            tag = " (new)" if a == 0 else (" (ended)" if b == 0 else "")
            d = b - a
            parts.append(f"{p}{tag} {'+' if d > 0 else '−'}${abs(d):,.2f}")
        if row[first] == 0:
            notes[(c, t)] = "New customer in this period: " + "; ".join(parts)
        elif row[last] == 0:
            notes[(c, t)] = "No longer billed"
        else:
            notes[(c, t)] = "; ".join(parts) or "No change"
    cust = cust.reset_index()
    cust["Change"] = cust[last] - cust[first]
    cust["Change %"] = [None if a == 0 else (b - a) / a for a, b in zip(cust[first], cust[last])]
    cust["What changed"] = [notes[(c, t)] for c, t in zip(cust["Customer"], cust["Type"])]
    cust = cust.sort_values("Change", key=lambda s: -s.abs()).reset_index(drop=True)

    groups = {}
    for prefix in config.GROUP_PREFIXES:
        g = df[df["Customer"].str.lower().str.startswith(prefix.lower())]
        if g.empty:
            continue
        mdr = g[g["product_description"].str.contains("MDR")]
        tbl = pd.DataFrame({
            "Tenants billed": g.groupby("month")["Customer"].nunique(),
            "MDR users": mdr[mdr["product_group"] == "User"].groupby("month")["quantity"].sum(),
            "MDR servers": mdr[mdr["product_group"] == "Server"].groupby("month")["quantity"].sum(),
            "MDR cost": mdr.groupby("month")["Cost"].sum(),
            "Total cost": g.groupby("month")["Cost"].sum(),
        }).reindex(months).fillna(0).T
        groups[prefix] = tbl
    return {"months": months, "by_line": by_line, "customers": cust, "groups": groups}


# ------------------------------------------------- Group license counts --
def _license_name(desc, group):
    """Short licence name plus its unit, e.g. 'MDR Plus users'."""
    p = re.sub(r"\s*-\s*(User|Users|Server|Servers)$", "", short_product(desc))
    return p, {"User": " users", "Server": " servers"}.get(group, "")


def group_license_counts(con, months, prefix):
    """License quantities (no costs) per tenant whose name starts with `prefix`.

    One row per tenant and licence, one column per month. Product moves from
    PRODUCT_MOVES are followed, so a tenant that moved from MDR Complete to
    MDR Plus stays on one row, with a note saying when it moved.
    """
    if not months:
        return pd.DataFrame()
    tn = tenants(con)
    moves = dict(config.PRODUCT_MOVES)

    def canonical(p):
        seen = set()
        while p in moves and p not in seen:  # follow Old>New chains
            seen.add(p)
            p = moves[p]
        return p

    q = "SELECT * FROM billing_lines WHERE month IN (%s)" % ",".join("?" * len(months))
    qty = defaultdict(lambda: [0.0] * len(months))
    names = defaultdict(lambda: [set() for _ in months])
    for l in con.execute(q, months):
        cust = customer_name(tn, l["account_id"], l["account_name"])
        if not cust.lower().startswith(prefix.lower()):
            continue
        prod, unit = _license_name(l["product_description"], l["product_group"])
        key = (cust, canonical(prod) + unit)
        i = months.index(l["month"])
        qty[key][i] += l["quantity"]
        names[key][i].add(prod)

    label = lambda m: dt.date.fromisoformat(m + "-01").strftime("%b %Y")
    full = lambda m: dt.date.fromisoformat(m + "-01").strftime("%B")
    rows = []
    for (cust, lic), v in qty.items():
        seen = [i for i, x in enumerate(v) if x]
        notes = []
        if seen and seen[0] > 0:
            notes.append(f"New in {full(months[seen[0]])}")
        if seen and seen[-1] < len(months) - 1:
            notes.append(f"Not billed after {full(months[seen[-1]])}")
        prods = [names[(cust, lic)][i] for i in seen]
        for a, b, i in zip(prods, prods[1:], seen[1:]):
            if a and b and a != b:
                notes.append(f"Moved from {', '.join(sorted(a))} to {', '.join(sorted(b))} in {full(months[i])}")
        row = {"Tenant": cust, "License": lic}
        row.update({label(m): int(round(x)) for m, x in zip(months, v)})
        row[f"Change {label(months[0])} to {label(months[-1])}"] = int(round(v[-1] - v[0]))
        row["Notes"] = "; ".join(n if i == 0 else n[0].lower() + n[1:] for i, n in enumerate(notes))
        rows.append(row)
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.sort_values(["Tenant", "License"], key=lambda s: s.str.lower()).reset_index(drop=True)
    num = [c for c in df.columns if c not in ("Tenant", "License", "Notes")]
    totals = df.groupby("License")[num].sum().reset_index()
    totals.insert(0, "Tenant", f"Total, all {prefix} tenants")
    totals["Notes"] = ""
    return pd.concat([df, totals], ignore_index=True)
