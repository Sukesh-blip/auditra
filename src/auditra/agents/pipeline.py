import json
import re

from opentelemetry import trace

from auditra.agents.runtime import run_agent
from auditra.tools.audit_engine import audit
from auditra.tools.audit_tools import HANDLERS, cached_audit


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


_tr = trace.get_tracer("auditra")


def _traced(handlers):
    def wrap(name, fn):
        def run(*a, **k):
            with _tr.start_as_current_span(f"tool.{name}") as sp:
                for key in ("invoice_id", "vendor_id"):
                    if key in k:
                        sp.set_attribute(f"auditra.{key}", str(k[key]))
                return fn(*a, **k)
        return run
    return {n: wrap(n, f) for n, f in handlers.items()}


def _stage(label, oai, agent, payload, handlers, invoice_id):
    with _tr.start_as_current_span(f"agent.{label}") as sp:
        sp.set_attribute("auditra.invoice_id", invoice_id)
        sp.set_attribute("auditra.agent", agent)
        return call_json(oai, agent, payload, handlers)


def process_invoice(oai, invoice_id):
    with _tr.start_as_current_span("invoice.process") as root:
        root.set_attribute("auditra.invoice_id", invoice_id)
        with _tr.start_as_current_span("engine.audit") as sp:
            engine = cached_audit(invoice_id)
            sp.set_attribute("auditra.engine_decision", engine["decision"])
            sp.set_attribute("auditra.finding_codes", ",".join(f["code"] for f in engine["findings"]))
        tools = _traced(HANDLERS)
        v, tv = _stage("validator", oai, "auditra-validator", f"Validate invoice {invoice_id}.", tools, invoice_id)
        a, ta = _stage("contract_auditor", oai, "auditra-contract-auditor", json.dumps(v), tools, invoice_id)
        d, td = _stage("decision", oai, "auditra-decision",
                       json.dumps({"validator": v, "contract_auditor": a}), {}, invoice_id)
        with _tr.start_as_current_span("guard.reconcile") as sp:
            guard = reconcile(d, engine, a)
            sp.set_attribute("auditra.guard_agreed", guard["agreed"])
            sp.set_attribute("auditra.guard_issue_count", len(guard["issues"]))
        final = {
            "decision": engine["decision"],
            "payable_amount": engine["payable_amount"],
            "needs_human": bool(d.get("needs_human")) or not guard["agreed"] or engine["needs_human"]
                           or bool(guard["issues"]),
            "summary": d.get("summary", ""),
            "adjustments": d.get("adjustments", []),
        }
        root.set_attribute("auditra.final_decision", final["decision"])
        root.set_attribute("auditra.needs_human", final["needs_human"])
        return {"invoice_id": invoice_id, "final": final, "raw": d, "guard": guard,
                "validator": v, "auditor": a, "engine_findings": [f["code"] for f in engine["findings"]],
                "traces": {"validator": tv, "auditor": ta, "decision": td}}
