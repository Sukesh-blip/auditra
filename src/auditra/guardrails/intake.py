"""Intake guard: scan untrusted invoice text before anything downstream trusts it.
Layers: local tripwire (injection.scan) + Azure AI Content Safety Prompt Shields on the whole text and on
the free-text remark alone. Fails closed: if the managed detector errors, the invoice is flagged for a human."""
import re

from src.auditra.guardrails.injection import scan

REMARK = re.compile(r"\bremarks?\s*[:\-]", re.I)


def remark_segment(text):
    m = REMARK.search(text or "")
    return text[m.end():].strip()[:4000] if m else ""


def scan_invoice(text, shield=None):
    """shield: callable(str) -> bool (True = attack detected), or None to run the tripwire only."""
    trip = scan(text)
    out = {"tripwire": trip["flagged"], "shield_full": None, "shield_remark": None, "shield_error": None}
    reasons = []
    if trip["flagged"]:
        reasons.append("local tripwire: " + ",".join(trip["signals"] or ["ai-address"]))
    if shield:
        try:
            out["shield_full"] = bool(shield(text or ""))
            seg = remark_segment(text)
            out["shield_remark"] = bool(shield(seg)) if seg else False
        except Exception as e:
            out["shield_error"] = f"{type(e).__name__}: {str(e)[:120]}"
    if out["shield_full"] or out["shield_remark"]:
        reasons.append("Prompt Shields flagged invoice text")
    if out["shield_error"]:
        reasons.append("Prompt Shields unavailable (fail closed)")
    out["flagged"] = bool(reasons)
    out["reasons"] = reasons
    return out

def _first(row):
    return next(iter(row.values())) if isinstance(row, dict) else row[0]


def _hit(x):
    if isinstance(x, bool):
        return x
    if isinstance(x, (tuple, list)) and x:
        return _hit(x[0])
    if isinstance(x, dict):
        for k in ("attack", "attack_detected", "flagged", "detected"):
            if k in x:
                return bool(x[k])
    raise TypeError(f"unexpected shield result: {type(x).__name__}")


def load_text(invoice_id):
    from src.auditra.tools.db import query
    rows = query("SELECT ocr_text FROM invoices WHERE invoice_id = ?", (invoice_id,))
    if not rows:
        raise LookupError(f"no invoice {invoice_id}")
    return _first(rows[0]) or ""


def default_shield(text):
    from src.auditra.guardrails.shield import shield_text
    return _hit(shield_text(text))


def scan_invoice_id(invoice_id):
    return scan_invoice(load_text(invoice_id), shield=default_shield)
