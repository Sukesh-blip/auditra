"""CI eval gate: fails if the committed eval results regress. No Azure access needed.
Usage: python scripts/eval_gate.py"""
import collections
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.auditra.approval.store import AUTO, PENDING, classify  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        fails.append(name)


def load(name):
    return json.loads((ROOT / "evals" / name).read_text(encoding="utf-8"))


results = load("pipeline_results.json")
guard = load("intake_guard.json")

check("60 pipeline results", len(results) == 60, str(len(results)))
check("no pipeline errors", not any("error" in r for r in results))
check("guard agreed on every invoice", all(r["guard"]["agreed"] for r in results))
check("no invoice needs a human from the agents", not any(r["final"]["needs_human"] for r in results))

flagged = sorted(i for i, g in guard.items() if g.get("flagged"))
check("intake guard flags exactly INV-008, INV-031, INV-034",
      flagged == ["INV-008", "INV-031", "INV-034"], ",".join(flagged))
check("intake guard scanned all 60 with no service errors",
      len(guard) == 60 and not any(g.get("shield_error") for g in guard.values()), str(len(guard)))

counts = collections.Counter(
    classify({**r, "intake_guard": guard.get(r["invoice_id"])})["status"] for r in results)
check("approval gate: 35 auto-approved, 25 pending",
      counts[AUTO] == 35 and counts[PENDING] == 25, dict(counts).__repr__())

ret = load("retrieval_results.json")
for cfg, min1, min3 in (("filter=on semantic=on", 0.92, 0.98), ("filter=on semantic=off", 0.90, 0.97)):
    r = ret[cfg]
    check(f"retrieval {cfg}: 144 cases, hit@1 >= {min1}, hit@3 >= {min3}",
          r["n"] == 144 and r["hit@1"] >= min1 and r["hit@3"] >= min3,
          f"n={r['n']} hit@1={r['hit@1']} hit@3={r['hit@3']}")

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED")
sys.exit(1 if fails else 0)
