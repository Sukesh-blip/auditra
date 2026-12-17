"""Run every pipeline result through the approval gate. Usage: python scripts/seed_approvals.py [--reset]"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.auditra.approval import store  # noqa: E402


def seed(reset=False, path=ROOT / "evals" / "pipeline_results.json"):
    if reset:
        store.reset_schema()
    else:
        store.ensure_schema()
    results = json.load(open(path, encoding="utf-8"))
    created = store.register_many(results)
    return len(results), created


if __name__ == "__main__":
    total, created = seed(reset="--reset" in sys.argv)
    print(f"results {total}, newly registered {created}")
    print("status counts:", store.stats())
    for r in store.pending():
        print(f"  PENDING {r['invoice_id']} {r['engine_decision']:7} {r['payable_amount']:>10.2f}  {r['review_reason']}")