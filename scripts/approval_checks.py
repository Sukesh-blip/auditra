"""Phase 4 gate check. Usage: python scripts/approval_checks.py"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import pyodbc  # noqa: E402
import seed_approvals  # noqa: E402
from src.auditra.approval import store  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += 0 if ok else 1


def refused(name, fn, exc=store.RuleError):
    try:
        fn()
    except exc:
        return check(name, True)
    except Exception as e:  # wrong kind of error
        return check(f"{name} (unexpected {type(e).__name__}: {e})", False)
    check(name, False)


results = json.load(open(ROOT / "evals" / "pipeline_results.json", encoding="utf-8"))
total, _ = seed_approvals.seed(reset=True)

# independent expectation: clean APPROVE, no engine findings, no flags
exp_auto = {r["invoice_id"] for r in results
            if r["validator"]["engine_decision"] == "APPROVE" and not r["engine_findings"]
            and not r["final"]["needs_human"] and not r["validator"]["concerns"] and r["guard"]["agreed"]}
rows = store.query("SELECT * FROM dbo.approvals")
by = {r["invoice_id"]: r for r in rows}
auto = {i for i, r in by.items() if r["status"] == "AUTO_APPROVED"}

check("one approvals row per invoice", len(rows) == total)
check("auto-approved set equals clean-APPROVE set", auto == exp_auto)
check("everything else is PENDING", all(r["status"] == "PENDING" for i, r in by.items() if i not in auto))
check("no engine REJECT auto-approved", all(r["engine_decision"] != "REJECT" for i, r in by.items() if i in auto))
check("auto-approved rows carry approved_amount = engine amount",
      all(r["approved_amount"] == r["payable_amount"] for r in rows if r["status"] == "AUTO_APPROVED"))
check("every invoice has an audit row",
      store.query("SELECT COUNT(DISTINCT invoice_id) AS n FROM dbo.audit_log")[0]["n"] == total)

pend = lambda d: [i for i, r in by.items() if r["status"] == "PENDING" and r["engine_decision"] == d]
adjust, reject = pend("ADJUST"), pend("REJECT")
check("have pending ADJUST and REJECT invoices to test", len(adjust) >= 2 and len(reject) >= 1)
a1, a2, rj = adjust[0], adjust[1], reject[0]
done = next(iter(auto))

refused("engine REJECT cannot be approved", lambda: store.decide(rj, "APPROVE", "rev", "ok"))
refused("reject payable without note refused", lambda: store.decide(a1, "REJECT", "rev"))
refused("reject payable with blank note refused", lambda: store.decide(a1, "REJECT", "rev", "   "))
refused("unknown action refused", lambda: store.decide(a1, "EDIT", "rev", "x"))
refused("blank actor refused", lambda: store.decide(a1, "APPROVE", " ", "x"))
refused("auto-approved is final", lambda: store.decide(done, "REJECT", "rev", "x"))
refused("unknown invoice refused", lambda: store.decide("INV-999", "APPROVE", "rev"))
check("refused attempts left a1 PENDING", store.get(a1)["status"] == "PENDING")

r = store.decide(a1, "APPROVE", "rev@test", "looks right")
check("approve pays exactly the engine amount", r["status"] == "APPROVED" and r["approved_amount"] == by[a1]["payable_amount"])
refused("decided invoice is final", lambda: store.decide(a1, "REJECT", "rev", "changed my mind"))
r = store.decide(a2, "REJECT", "rev@test", "disputed with vendor")
check("reject with note works, pays 0", r["status"] == "REJECTED" and r["approved_amount"] == 0)
r = store.decide(rj, "REJECT", "rev@test")
check("engine REJECT confirmed without note", r["status"] == "REJECTED")
check("audit trail for approved invoice is QUEUED then APPROVE",
      [t["action"] for t in store.trail(a1)] == ["QUEUED", "APPROVE"])

n_before = store.query("SELECT COUNT(*) AS n FROM dbo.audit_log")[0]["n"]
refused("audit_log UPDATE blocked", lambda: store.execute("UPDATE dbo.audit_log SET actor='x'"), pyodbc.Error)
refused("audit_log DELETE blocked", lambda: store.execute("DELETE FROM dbo.audit_log"), pyodbc.Error)
check("audit_log row count unchanged", store.query("SELECT COUNT(*) AS n FROM dbo.audit_log")[0]["n"] == n_before)

again = store.register(next(x for x in results if x["invoice_id"] == a1))
check("register is idempotent", again["created"] is False and again["status"] == "APPROVED")
check("idempotent register added no audit rows",
      store.query("SELECT COUNT(*) AS n FROM dbo.audit_log")[0]["n"] == n_before)

seed_approvals.seed(reset=True)  # leave a clean queue
print("\nALL PASSED" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)