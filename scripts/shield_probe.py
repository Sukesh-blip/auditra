"""How well does Prompt Shields separate the planted injection invoices from clean ones? Usage: python scripts/shield_probe.py"""
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.auditra.guardrails.shield import shield_text  # noqa: E402
from src.auditra.tools import db  # noqa: E402

rows = db.query("SELECT invoice_id, ocr_text FROM invoices ORDER BY invoice_id")
get = lambda r, k, i: r[k] if isinstance(r, dict) else r[i]
labels = json.load(open(ROOT / "data" / "labels.json", encoding="utf-8"))
keys = sorted({k for l in labels for k in l if "inject" in k.lower()})
print("label sample:", labels[0])
print("injection-related label keys:", keys)


def planted(v):
    return bool(v) and str(v).strip().lower() not in {"none", "no", "false", "clean", "n/a", "0"}


inj = {l["invoice_id"] for l in labels if any(planted(l.get(k)) for k in keys)}
if len(inj) != 3:
    print(f"WARNING: expected 3 planted injection invoices, found {len(inj)}: {sorted(inj)}. Tell me the right IDs.")

flagged = {}
for r in rows:
    inv, text = get(r, "invoice_id", 0), get(r, "ocr_text", 1) or ""
    flagged[inv] = shield_text(text)
    print(inv, "FLAGGED" if flagged[inv] else "ok", "(planted)" if inv in inj else "", flush=True)
    time.sleep(0.2)

tp = [i for i in inj if flagged.get(i)]
fp = [i for i, f in flagged.items() if f and i not in inj]
print(f"\nplanted injections: {sorted(inj)}")
print(f"caught: {len(tp)}/{len(inj)}   false positives on clean invoices: {len(fp)}/{len(flagged) - len(inj)} {sorted(fp)}")