import collections, json, pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from auditra.tools.audit_engine import _q, audit
from auditra.tools.db import connect

labels = json.loads((ROOT / "data" / "labels.json").read_text(encoding="utf-8"))
conn = connect()
n = len(labels)
dec_ok = code_ok = tot_ok = tot_n = 0
conf = collections.Counter()
bad = []
for l in labels:
    r = audit(l["invoice_id"], conn)
    got = {f["code"] for f in r["findings"]}
    exp = set(l["errors"])
    d = r["decision"] == l["expected_decision"]
    c = got == exp
    t = True
    if l["correct_total"] is not None:
        tot_n += 1
        t = r["corrected"] is not None and abs(r["corrected"]["total"] - l["correct_total"]) <= 0.05
        tot_ok += t
    dec_ok += d
    code_ok += c
    conf[(l["expected_decision"], r["decision"])] += 1
    if not (d and c and t):
        bad.append((l["invoice_id"], l["vendor_id"], sorted(exp), sorted(got), l["expected_decision"],
                    r["decision"], l["correct_total"], r["corrected"]["total"] if r["corrected"] else None))

print(f"decision match   {dec_ok}/{n}")
print(f"error-code match {code_ok}/{n}")
print(f"corrected total  {tot_ok}/{tot_n}")
print("confusion (expected, got):", dict(conf))
print("\nmismatches:")
for b in bad[:15]:
    print(" ", b)
print("\nvendor terms:")
for v in _q(conn, "SELECT vendor_id, fuel_cap_pct, late_penalty_pct_per_day, late_penalty_cap_pct, "
                  "detention_free_hours, detention_rate_per_hour, gst_pct FROM vendors ORDER BY vendor_id"):
    print(" ", v)
conn.close()