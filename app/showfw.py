"""Print everything stored about one firewall serial: inventory, licenses (raw, as Sophos sent them),
how the console reads each license, and the latest usage-report lines. Contains no secrets."""
import json
import sys

from app import analysis, db


def main(serial):
    serial = serial.strip().upper()
    con = db.connect()
    snap = analysis.latest_fw_snapshot(con)
    print(f"Serial {serial}, latest firewall snapshot {snap}\n")
    inv = con.execute("SELECT * FROM fw_inventory WHERE snap_date=? AND serial=?", (snap, serial)).fetchone()
    print("== In Central (inventory) ==")
    print(json.dumps(dict(inv), indent=2) if inv else "Not registered in Central on this date.")
    lic = con.execute("SELECT * FROM fw_licenses WHERE snap_date=? AND serial=?", (snap, serial)).fetchone()
    print("\n== Licenses ==")
    if not lic:
        print("No license record for this serial on this date.")
    else:
        L = dict(lic)
        items = json.loads(L.pop("licenses_json") or "[]")
        print(json.dumps(L, indent=2))
        model = L.get("model") or (dict(inv).get("model") if inv else None)
        for i, l in enumerate(items, 1):
            how = "BASE (ignored)" if analysis.fw_is_base(l, serial, model) else f"counted as {l.get('type')}"
            print(f"\n-- license {i}: {how}")
            print(json.dumps(l, indent=2))
    months = analysis.billing_months(con)
    print(f"\n== Usage report {months[-1] if months else '(none)'} ==")
    rows = con.execute("SELECT * FROM billing_lines WHERE month=? AND serial=?", (months[-1], serial)).fetchall() if months else []
    for r in rows:
        print(json.dumps(dict(r), indent=2))
    if not rows:
        print("Not on the latest usage report.")
    others = con.execute("SELECT DISTINCT serial FROM billing_lines WHERE month=? AND serial LIKE ?",
                         (months[-1] if months else "", f"%{serial[-6:]}%")).fetchall()
    near = [o["serial"] for o in others if o["serial"] != serial]
    if near:
        print("\nSimilar serials on the report:", ", ".join(near))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: bash show-firewall.sh SERIAL")
    main(sys.argv[1])
