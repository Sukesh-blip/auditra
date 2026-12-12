"""Run prebuilt-invoice on data/invoices/*.pdf, cache raw results, score vs labels.json."""
import json
import sys
from pathlib import Path

from azure.ai.documentintelligence import DocumentIntelligenceClient
from azure.ai.documentintelligence.models import AnalyzeDocumentRequest
from azure.identity import DefaultAzureCredential

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "extracted_raw"
RAW.mkdir(parents=True, exist_ok=True)


def load_env():
    env = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"')
    return env


ENV = load_env()
client = DocumentIntelligenceClient(ENV["DOCINT_ENDPOINT"], DefaultAzureCredential())


def analyze(inv_id):
    cache = RAW / f"{inv_id}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    data = (ROOT / "data" / "invoices" / f"{inv_id}.pdf").read_bytes()
    poller = client.begin_analyze_document("prebuilt-invoice", AnalyzeDocumentRequest(bytes_source=data))
    result = poller.result().as_dict()
    cache.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return result


def fval(fields, name):
    f = fields.get(name)
    if not f:
        return None
    t = f.get("type")
    if t == "currency":
        return (f.get("valueCurrency") or {}).get("amount")
    if t == "date":
        return f.get("valueDate")
    if t == "string":
        return f.get("valueString") or f.get("content")
    return f.get("content")


def extract(result):
    docs = result.get("documents") or []
    if not docs:
        return {}
    fl = docs[0].get("fields", {})
    items = (fl.get("Items") or {}).get("valueArray") or []
    return {
        "invoice_number": fval(fl, "InvoiceId"),
        "invoice_date": str(fval(fl, "InvoiceDate")) if fval(fl, "InvoiceDate") else None,
        "vendor_name": fval(fl, "VendorName"),
        "vendor_gstin": fval(fl, "VendorTaxId"),
        "po_number": fval(fl, "PurchaseOrder"),
        "subtotal": fval(fl, "SubTotal"),
        "total_tax": fval(fl, "TotalTax"),
        "invoice_total": fval(fl, "InvoiceTotal"),
        "line_count": len(items),
        "confidence": {k: round(v.get("confidence", 0), 3) for k, v in fl.items() if k != "Items"},
    }


def norm(s):
    return "".join(str(s).upper().split()) if s is not None else ""


def match(field, got, want):
    if got is None:
        return False
    if field in ("subtotal", "total_tax", "invoice_total"):
        return abs(float(got) - float(want)) <= 0.01
    if field == "line_count":
        return int(got) == int(want)
    if field == "vendor_name":
        return norm(got).replace(".", "").replace(",", "") == norm(want).replace(".", "").replace(",", "")
    return norm(got) == norm(want)


labels = {l["invoice_id"]: l for l in json.loads((ROOT / "data" / "labels.json").read_text(encoding="utf-8"))}
spec = {i["invoice_id"]: i for i in json.loads((ROOT / "data" / "invoices_spec.json").read_text(encoding="utf-8"))}

out, hits, tot, miss = {}, {}, {}, []
by_layout = {0: [0, 0], 1: [0, 0], 2: [0, 0]}
for n, inv_id in enumerate(sorted(labels), 1):
    print(f"[{n}/60] {inv_id}", end="\r", file=sys.stderr)
    got = extract(analyze(inv_id))
    out[inv_id] = got
    layout = spec[inv_id]["layout"]
    for field, want in labels[inv_id]["extraction_truth"].items():
        ok = match(field, got.get(field), want)
        hits[field] = hits.get(field, 0) + ok
        tot[field] = tot.get(field, 0) + 1
        by_layout[layout][0] += ok
        by_layout[layout][1] += 1
        if not ok:
            miss.append((inv_id, layout, field, got.get(field), want))

(ROOT / "data" / "extracted.json").write_text(json.dumps(out, indent=2), encoding="utf-8")

print("\nField accuracy:")
for f in tot:
    print(f"  {f:<15} {hits[f]:>2}/{tot[f]}  {100 * hits[f] / tot[f]:.0f}%")
print("By layout:", {k: f"{v[0]}/{v[1]}" for k, v in by_layout.items()})
print(f"Mismatches: {len(miss)}")
for m in miss[:40]:
    print("  ", m)