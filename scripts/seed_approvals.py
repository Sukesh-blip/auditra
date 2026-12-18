"""Run every pipeline result through the approval gate. Usage: python scripts/seed_approvals.py [--reset]"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.auditra.approval import store  # noqa: E402


def seed(reset=False, path=ROOT / "evals" / "pipeline_results.json", skip=()):
    if reset:
        store.reset_schema()
    else:
        store.ensure_schema()
    results = [r for r in json.load(open(path, encoding="utf-8")) if r["invoice_id"] not in set(skip)]
    gpath = ROOT / "evals" / "intake_guard.json"
    if gpath.exists():
        guard = json.load(open(gpath, encoding="utf-8"))
        for r in results:
            r["intake_guard"] = guard.get(r["invoice_id"])
    created = store.register_many(results)
    return len(results), created


if __name__ == "__main__":
    skip = sys.argv[sys.argv.index("--skip") + 1].split(",") if "--skip" in sys.argv else []
    total, created = seed(reset="--reset" in sys.argv, skip=skip)
    print(f"results {total}, newly registered {created}")
    print("status counts:", store.stats())
    for r in store.pending():
        print(f"  PENDING {r['invoice_id']} {r['engine_decision']:7} {r['payable_amount']:>10.2f}  {r['review_reason']}")