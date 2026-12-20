import sys, json, pathlib, functools, collections
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import auditra.grounding.retrieve as rt

rt._embed = functools.lru_cache(maxsize=None)(rt._embed)  # embed each query once

EXPECTED = {
    "E1": ("Rates", "Schedule A"),
    "E2": "Invoicing And Purchase Orders",
    "E3": "Taxes",
    "E4": "Duplicate Invoices",
    "E5": "Late Delivery Penalty",
    "E6": "Fuel Surcharge",
    "E7": "Detention",
    "E8": "Invoicing And Purchase Orders",
}
PHRASINGS = {
    "E1": ["freight rate on the invoice is higher than the agreed rate card",
           "unit price billed does not match the contracted lane rate",
           "carrier charged a base rate different from Schedule A"],
    "E2": ["invoiced quantity exceeds the quantity ordered on the purchase order",
           "billed more trips than were delivered against the PO",
           "invoice lines quantity is above PO quantity"],
    "E3": ["GST charged at the wrong percentage on the invoice",
           "tax rate on the invoice is not 18 percent",
           "incorrect GST applied to taxable value"],
    "E4": ["same purchase order was already invoiced, this looks like a second invoice",
           "duplicate invoice with a different invoice number for the same PO",
           "carrier billed the same trip twice"],
    "E5": ["delivery arrived after the promised date but no penalty credit on the invoice",
           "late delivery and the delay credit was not deducted",
           "carrier delivered days late, was a penalty applied"],
    "E6": ["fuel surcharge on the invoice is more than the allowed percentage",
           "surcharge exceeds the contractual cap",
           "fuel charge billed above the permitted limit"],
    "E7": ["detention charged although loading time was within free hours",
           "detention billed without supporting delivery record hours",
           "carrier charged detention for unloading under the free time"],
    "E8": ["invoice references a purchase order that is closed",
           "PO validity date has expired but carrier still invoiced against it",
           "invoice raised against an expired purchase order"],
}

clauses = json.loads((ROOT / "data" / "clauses.json").read_text(encoding="utf-8"))
vendors = {c["vendor_id"]: c["vendor_name"] for c in clauses}
title_of = {c["id"]: c["title"] for c in clauses}

def run(use_filter, semantic):
    hit1 = hit3 = n = 0
    per_err = collections.defaultdict(lambda: [0, 0, 0])
    misses = []
    for err, qs in PHRASINGS.items():
        for vid, vname in vendors.items():
            for q in qs:
                query = q if use_filter else f"{vname}: {q}"
                res = rt.retrieve_clauses(query, vid if use_filter else None, k=3, semantic=semantic, fallback=False)
                ok = [r["vendor_id"] == vid and r["title"].startswith(EXPECTED[err]) for r in res]
                n += 1; per_err[err][2] += 1
                if ok and ok[0]: hit1 += 1; per_err[err][0] += 1
                if any(ok): hit3 += 1; per_err[err][1] += 1
                else: misses.append((err, vid, q, [r["citation"] for r in res]))
    return n, hit1, hit3, per_err, misses

NOSEM = "--no-semantic" in sys.argv
SEMS = (False,) if NOSEM else (True, False)
OUT = ROOT / "evals" / ("retrieval_results_nosemantic.json" if NOSEM else "retrieval_results.json")
BEST = "filter=on semantic=off" if NOSEM else "filter=on semantic=on"
results = {}
for use_filter in (True, False):
    for semantic in SEMS:
        name = f"filter={'on' if use_filter else 'off'} semantic={'on' if semantic else 'off'}"
        n, h1, h3, per_err, misses = run(use_filter, semantic)
        results[name] = {"n": n, "hit@1": round(h1 / n, 3), "hit@3": round(h3 / n, 3),
                         "per_error": {k: v for k, v in per_err.items()},
                         "misses": misses[:10]}
        print(f"{name:32s} n={n} hit@1={h1/n:.1%} hit@3={h3/n:.1%}")

OUT.write_text(json.dumps(results, indent=2), encoding="utf-8")
best = results[BEST]
print(f"\nPer-error [hit@1, hit@3, n] for {BEST}:")
for k, v in best["per_error"].items():
    print(" ", k, v)
print(f"\nSample misses ({BEST}):")
for m in best["misses"][:5]:
    print(" ", m)