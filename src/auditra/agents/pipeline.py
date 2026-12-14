import json
import re

from auditra.agents.runtime import run_agent
from auditra.tools.audit_engine import audit
from auditra.tools.audit_tools import HANDLERS


def _parse(text):
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    return json.loads(t)


def call_json(oai, agent, payload, handlers, retries=1):
    for _ in range(retries + 1):
        text, trace = run_agent(oai, agent, payload, handlers)
        try:
            return _parse(text), trace
        except json.JSONDecodeError:
            payload += "\n\nYour previous reply was not valid JSON. Reply with one JSON object only."
    raise ValueError(f"{agent}: no valid JSON after retry")


def reconcile(d, engine, auditor):
    issues = []
    if d.get("decision") != engine["decision"]:
        issues.append(f"decision {d.get('decision')} != engine {engine['decision']}")
    try:
        if abs(float(d.get("payable_amount")) - engine["payable_amount"]) > 0.05:
            issues.append(f"payable {d.get('payable_amount')} != engine {engine['payable_amount']}")
    except (TypeError, ValueError):
        issues.append("payable_amount missing or not a number")
    codes = {f["code"] for f in engine["findings"]}
    cited = {x.get("code") for x in d.get("adjustments", []) if x.get("citation")}
    missing = sorted(codes - cited - {"UNMATCHED"})
    if missing:
        issues.append(f"no citation for {missing}")
    bad = [c.get("code") for c in auditor.get("clause_checks", []) if not c.get("supports_finding")]
    if bad:
        issues.append(f"clause does not support finding {bad}")
    hard = any(i.startswith(("decision", "payable")) for i in issues)
    return {"agreed": not hard, "issues": issues}


def process_invoice(oai, invoice_id):
    engine = audit(invoice_id)
    v, tv = call_json(oai, "auditra-validator", f"Validate invoice {invoice_id}.", HANDLERS)
    a, ta = call_json(oai, "auditra-contract-auditor", json.dumps(v), HANDLERS)
    d, td = call_json(oai, "auditra-decision", json.dumps({"validator": v, "contract_auditor": a}), {})
    guard = reconcile(d, engine, a)
    final = {
        "decision": engine["decision"],
        "payable_amount": engine["payable_amount"],
        "needs_human": bool(d.get("needs_human")) or not guard["agreed"] or engine["needs_human"]
                       or bool(guard["issues"]),
        "summary": d.get("summary", ""),
        "adjustments": d.get("adjustments", []),
    }
    return {"invoice_id": invoice_id, "final": final, "raw": d, "guard": guard,
            "validator": v, "auditor": a, "engine_findings": [f["code"] for f in engine["findings"]],
            "traces": {"validator": tv, "auditor": ta, "decision": td}}