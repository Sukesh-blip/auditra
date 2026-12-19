"""Tools exposed to Foundry agents. Read-only. Never returns invoice ocr_text."""
import copy
import json
import threading
import time

from auditra.grounding.retrieve import retrieve_clauses
from auditra.tools.audit_engine import audit
from auditra.tools.db import query


def get_invoice_facts(invoice_id: str) -> dict:
    inv = query("SELECT invoice_id, invoice_number, invoice_date, vendor_id, po_number, subtotal, total_tax, "
                "invoice_total FROM invoices WHERE invoice_id=?", (invoice_id,))
    if not inv:
        return {"error": f"unknown invoice {invoice_id}"}
    inv = inv[0]
    return {
        "invoice": inv,
        "invoice_lines": query("SELECT line_no, description, qty, unit_rate, amount FROM invoice_lines "
                               "WHERE invoice_id=? ORDER BY line_no", (invoice_id,)),
        "vendor_terms": query("SELECT * FROM vendors WHERE vendor_id=?", (inv["vendor_id"],))[0],
        "purchase_order": (query("SELECT po_number, issue_date, valid_until, status FROM purchase_orders "
                                 "WHERE po_number=?", (inv["po_number"],)) or [None])[0],
        "po_lines": query("SELECT line_no, lane, vehicle, qty, unit_rate, trips_delivered FROM po_lines "
                          "WHERE po_number=? ORDER BY line_no", (inv["po_number"],)),
        "delivery": (query("SELECT promised_date, actual_date, days_late, detention_hours FROM deliveries "
                           "WHERE po_number=?", (inv["po_number"],)) or [None])[0],
        "other_invoices_on_same_po": query("SELECT invoice_id, invoice_number, invoice_date, invoice_total "
                                           "FROM invoices WHERE po_number=? AND invoice_id<>?",
                                           (inv["po_number"], invoice_id)),
    }


_cache = {}
_cache_lock = threading.Lock()


def cached_audit(invoice_id, ttl=120):
    """Engine result shared by the pipeline and the run_audit tool: one audit per invoice per run."""
    now = time.time()
    with _cache_lock:
        hit = _cache.get(invoice_id)
        if hit and now - hit[0] < ttl:
            return copy.deepcopy(hit[1])
    res = audit(invoice_id)
    with _cache_lock:
        _cache[invoice_id] = (now, res)
    return copy.deepcopy(res)


def run_audit(invoice_id: str) -> dict:
    try:
        return cached_audit(invoice_id)
    except KeyError:
        return {"error": f"unknown invoice {invoice_id}"}


def search_contract_clauses(query_text: str, vendor_id: str) -> dict:
    res = retrieve_clauses(query_text, vendor_id=vendor_id, k=3)
    return {"clauses": [{"citation": r["citation"], "text": r["text"]} for r in res]}


HANDLERS = {
    "get_invoice_facts": get_invoice_facts,
    "run_audit": run_audit,
    "search_contract_clauses": search_contract_clauses,
}


def _schema(**props):
    return {"type": "object",
            "properties": {k: {"type": "string", "description": d} for k, d in props.items()},
            "required": list(props), "additionalProperties": False}


TOOL_DEFS = {
    "get_invoice_facts": ("Read-only facts for one invoice: header, lines, vendor contract terms, PO, PO lines, "
                          "delivery record, other invoices on the same PO.",
                          _schema(invoice_id="Invoice id such as INV-002")),
    "run_audit": ("Deterministic audit of one invoice: findings with codes E1-E8, corrected totals, decision, "
                  "payable amount.", _schema(invoice_id="Invoice id such as INV-002")),
    "search_contract_clauses": ("Hybrid search over the vendor's contract clauses; returns citations with clause "
                                "text.", _schema(query_text="What to look up, e.g. 'late delivery penalty'",
                                                 vendor_id="Vendor id such as V02")),
}


def foundry_tools(names):
    from azure.ai.projects.models import FunctionTool
    return [FunctionTool(name=n, description=TOOL_DEFS[n][0], parameters=TOOL_DEFS[n][1], strict=True)
            for n in names]