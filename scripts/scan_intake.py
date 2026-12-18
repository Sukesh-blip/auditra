"""Scan every invoice's OCR text with the intake guard. Writes evals/intake_guard.json. Usage: python scripts/scan_intake.py"""
import json
import pathlib
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.auditra.guardrails.intake import scan_invoice_id  # noqa: E402

ids = sorted(r["invoice_id"] for r in json.load(open(ROOT / "evals" / "pipeline_results.json", encoding="utf-8")))


def one(i):
    try:
        return i, scan_invoice_id(i)
    except Exception as e:
        return i, {"flagged": True, "reasons": [f"scan failed, fail closed: {type(e).__name__}: {str(e)[:100]}"]}


with ThreadPoolExecutor(4) as ex:
    out = dict(ex.map(one, ids))
json.dump(out, open(ROOT / "evals" / "intake_guard.json", "w", encoding="utf-8"), indent=1)
flagged = [i for i in ids if out[i]["flagged"]]
print(f"scanned {len(ids)}, flagged {len(flagged)}")
for i in flagged:
    print(" ", i, "|", "; ".join(out[i]["reasons"]))
errs = [i for i in ids if out[i].get("shield_error") or any("scan failed" in r for r in out[i]["reasons"])]
print("scan errors:", errs or "none")
print("expected flagged: INV-008, INV-031, INV-034")
