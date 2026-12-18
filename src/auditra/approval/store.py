"""Approval gate. Rules are pure functions; storage is Azure SQL (approvals + append-only audit_log)."""
import datetime as dt
import decimal
import json
import threading
import time

import pyodbc

PENDING, AUTO, APPROVED, REJECTED = "PENDING", "AUTO_APPROVED", "APPROVED", "REJECTED"
STATUSES = (PENDING, AUTO, APPROVED, REJECTED)


class RuleError(Exception):
    """A business rule refused the operation."""


# ---------------------------------------------------------------- pure rules

def _num(x):
    return round(float(x or 0), 2)


def classify(result):
    """Decide the initial status of one pipeline result. Auto-approve only a clean APPROVE."""
    v = result.get("validator") or {}
    f = result.get("final") or {}
    g = result.get("guard") or {}
    engine = v.get("engine_decision") or f.get("decision")
    payable = _num(v.get("payable_amount", f.get("payable_amount")))
    codes = [x.get("code") for x in (v.get("findings") or [])] or list(result.get("engine_findings") or [])

    reasons = []
    if engine != "APPROVE":
        reasons.append(f"engine decision is {engine}")
    if codes:
        reasons.append("findings: " + ",".join(codes))
    if f.get("adjustments"):
        reasons.append("final decision lists adjustments")
    if f.get("needs_human"):
        reasons.append("agents asked for a human")
    if v.get("concerns"):
        reasons.append("validator concerns")
    if not g.get("agreed", False):
        reasons.append("guard disagreed with agents")
    if f.get("decision") != engine:
        reasons.append("final decision differs from engine")
    if _num(f.get("payable_amount")) != payable:
        reasons.append("final payable differs from engine")
    ig = result.get("intake_guard") or {}
    if ig.get("flagged"):
        reasons.append("possible prompt injection: " + "; ".join(ig.get("reasons") or ["flagged"]))

    return {
        "status": AUTO if not reasons else PENDING,
        "engine_decision": engine,
        "payable_amount": payable,
        "needs_human": bool(f.get("needs_human")),
        "codes": codes,
        "reasons": reasons,
        "summary": f.get("summary"),
    }


def check_decision(status, engine_decision, action, actor, note):
    """Raise RuleError if a human decision is not allowed."""
    if action not in ("APPROVE", "REJECT"):
        raise RuleError("action must be APPROVE or REJECT")
    if not (actor or "").strip():
        raise RuleError("actor is required")
    if status != PENDING:
        raise RuleError(f"invoice is already {status}; decisions are final")
    if action == "APPROVE" and engine_decision == "REJECT":
        raise RuleError("an engine REJECT cannot be approved")
    if action == "REJECT" and engine_decision != "REJECT" and not (note or "").strip():
        raise RuleError("a note is required to reject a payable invoice")


# ------------------------------------------------------------------- storage

def _connect():
    try:
        from src.auditra.tools import db
    except ImportError:
        from auditra.tools import db
    conn = db.connect()
    conn.autocommit = False
    return conn


def _clean(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    return v


def _fetch(cur):
    cols = [c[0] for c in cur.description]
    return [{k: _clean(v) for k, v in zip(cols, r)} for r in cur.fetchall()]


DDL = [
    """IF OBJECT_ID('dbo.approvals') IS NULL
CREATE TABLE dbo.approvals (
  invoice_id NVARCHAR(20) NOT NULL PRIMARY KEY,
  status NVARCHAR(20) NOT NULL
    CONSTRAINT ck_approvals_status CHECK (status IN ('PENDING','AUTO_APPROVED','APPROVED','REJECTED')),
  engine_decision NVARCHAR(10) NOT NULL,
  payable_amount DECIMAL(14,2) NOT NULL,
  approved_amount DECIMAL(14,2) NULL,
  needs_human BIT NOT NULL,
  flags NVARCHAR(MAX) NULL,
  summary NVARCHAR(MAX) NULL,
  review_reason NVARCHAR(500) NULL,
  created_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
  decided_by NVARCHAR(100) NULL,
  decided_at DATETIME2 NULL,
  decision_note NVARCHAR(1000) NULL)""",
    """IF OBJECT_ID('dbo.audit_log') IS NULL
CREATE TABLE dbo.audit_log (
  id BIGINT IDENTITY(1,1) PRIMARY KEY,
  ts DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
  invoice_id NVARCHAR(20) NOT NULL,
  actor NVARCHAR(100) NOT NULL,
  action NVARCHAR(30) NOT NULL,
  from_status NVARCHAR(20) NULL,
  to_status NVARCHAR(20) NOT NULL,
  note NVARCHAR(1000) NULL,
  detail NVARCHAR(MAX) NULL)""",
    """IF OBJECT_ID('dbo.trg_audit_log_immutable','TR') IS NULL
EXEC('CREATE TRIGGER dbo.trg_audit_log_immutable ON dbo.audit_log
INSTEAD OF UPDATE, DELETE AS BEGIN THROW 50001, ''audit_log is append-only'', 1; END')""",
]


_CONN = None
_LAST = 0.0


def _drop():
    global _CONN
    if _CONN is not None:
        try:
            _CONN.close()
        except Exception:
            pass
    _CONN = None


def _acquire():
    """One connection per process. Ping it if idle for a while, reconnect if dead."""
    global _CONN
    if _CONN is not None and time.time() - _LAST > 20:
        try:
            _CONN.cursor().execute("SELECT 1").fetchone()
            _CONN.rollback()
        except Exception:
            _drop()
    if _CONN is None:
        _CONN = _connect()
    return _CONN


def _run_unlocked(fn, attempts=3):
    """Run fn(cursor) in one transaction on the shared connection. Connection failures reconnect and retry."""
    global _LAST
    for n in range(1, attempts + 1):
        try:
            conn = _acquire()
            out = fn(conn.cursor())
            conn.commit()
            _LAST = time.time()
            return out
        except pyodbc.OperationalError:
            _drop()
            if n == attempts:
                raise
            time.sleep(2 * n)
        except Exception:
            try:
                _CONN.rollback()
            except Exception:
                pass
            raise


_LOCK = threading.RLock()


def _run(fn, attempts=3):
    with _LOCK:
        return _run_unlocked(fn, attempts)


def ensure_schema():
    def go(cur):
        for stmt in DDL:
            cur.execute(stmt)
    _run(go)


def reset_schema():
    """Dev only: drop both tables (the trigger goes with audit_log) and recreate."""
    def go(cur):
        cur.execute("IF OBJECT_ID('dbo.audit_log') IS NOT NULL DROP TABLE dbo.audit_log")
        cur.execute("IF OBJECT_ID('dbo.approvals') IS NOT NULL DROP TABLE dbo.approvals")
    _run(go)
    ensure_schema()


def query(sql, params=()):
    return _run(lambda cur: _fetch(cur.execute(sql, params)))


def execute(sql, params=()):
    """Raw statement, used by checks to prove the audit trigger blocks tampering."""
    return _run(lambda cur: cur.execute(sql, params).rowcount)


def _log(cur, invoice_id, actor, action, from_status, to_status, note, detail):
    cur.execute(
        "INSERT INTO dbo.audit_log (invoice_id, actor, action, from_status, to_status, note, detail) "
        "VALUES (?,?,?,?,?,?,?)",
        invoice_id, actor, action, from_status, to_status, note, json.dumps(detail),
    )


def get(invoice_id):
    rows = query("SELECT * FROM dbo.approvals WHERE invoice_id=?", (invoice_id,))
    return rows[0] if rows else None


def register(result, actor="system"):
    """Put one pipeline result through the gate. Idempotent: an existing row is returned untouched."""
    inv = result["invoice_id"]
    c = classify(result)
    reason = "; ".join(c["reasons"]) or "clean approve, no flags"

    def go(cur):
        cur.execute("SELECT 1 FROM dbo.approvals WHERE invoice_id=?", inv)
        if cur.fetchone():
            return False
        cur.execute(
            "INSERT INTO dbo.approvals (invoice_id,status,engine_decision,payable_amount,needs_human,"
            "flags,summary,review_reason,approved_amount) VALUES (?,?,?,?,?,?,?,?,?)",
            inv, c["status"], c["engine_decision"], c["payable_amount"], int(c["needs_human"]),
            json.dumps(c["codes"]), c["summary"], reason[:500],
            c["payable_amount"] if c["status"] == AUTO else None,
        )
        _log(cur, inv, actor, "AUTO_APPROVE" if c["status"] == AUTO else "QUEUED",
             None, c["status"], reason[:1000],
             {"engine_decision": c["engine_decision"], "payable_amount": c["payable_amount"], "codes": c["codes"]})
        return True

    created = _run(go)
    return {"created": created, **get(inv)}


def register_many(results, actor="system"):
    """Seed many pipeline results in one transaction (multi-row inserts). Existing rows are skipped."""
    items = [(r["invoice_id"], classify(r)) for r in results]

    def go(cur):
        cur.execute("SELECT invoice_id FROM dbo.approvals")
        have = {r[0] for r in cur.fetchall()}
        new = [(i, c) for i, c in items if i not in have]
        for k in range(0, len(new), 100):
            chunk = new[k:k + 100]
            ap, lg = [], []
            for inv, c in chunk:
                reason = ("; ".join(c["reasons"]) or "clean approve, no flags")[:500]
                ap += [inv, c["status"], c["engine_decision"], c["payable_amount"], int(c["needs_human"]),
                       json.dumps(c["codes"]), c["summary"], reason,
                       c["payable_amount"] if c["status"] == AUTO else None]
                lg += [inv, actor, "AUTO_APPROVE" if c["status"] == AUTO else "QUEUED", None, c["status"], reason,
                       json.dumps({"engine_decision": c["engine_decision"],
                                   "payable_amount": c["payable_amount"], "codes": c["codes"]})]
            cur.execute(
                "INSERT INTO dbo.approvals (invoice_id,status,engine_decision,payable_amount,needs_human,"
                "flags,summary,review_reason,approved_amount) VALUES " + ",".join(["(?,?,?,?,?,?,?,?,?)"] * len(chunk)), ap)
            cur.execute(
                "INSERT INTO dbo.audit_log (invoice_id,actor,action,from_status,to_status,note,detail) VALUES "
                + ",".join(["(?,?,?,?,?,?,?)"] * len(chunk)), lg)
        return len(new)

    return _run(go)


def decide(invoice_id, action, actor, note=None):
    """A human approves or rejects. Amount is never an input: approval pays the engine's amount."""
    note = (note or "").strip() or None

    def go(cur):
        cur.execute("SELECT status, engine_decision, payable_amount FROM dbo.approvals WHERE invoice_id=?", invoice_id)
        rows = _fetch(cur)
        if not rows:
            raise RuleError(f"unknown invoice {invoice_id}")
        row = rows[0]
        check_decision(row["status"], row["engine_decision"], action, actor, note)
        new = APPROVED if action == "APPROVE" else REJECTED
        amount = row["payable_amount"] if action == "APPROVE" else 0.0
        cur.execute(
            "UPDATE dbo.approvals SET status=?, approved_amount=?, decided_by=?, decided_at=SYSUTCDATETIME(), "
            "decision_note=? WHERE invoice_id=? AND status='PENDING'",
            new, amount, actor.strip(), note, invoice_id,
        )
        if cur.rowcount != 1:
            raise RuleError("invoice was decided by someone else; refresh")
        _log(cur, invoice_id, actor.strip(), action, PENDING, new, note, {"approved_amount": amount})

    _run(go, attempts=1)  # no retry: a dropped commit must not turn into a second decision
    return get(invoice_id)


def pending():
    return query("SELECT * FROM dbo.approvals WHERE status='PENDING' ORDER BY invoice_id")


def trail(invoice_id):
    return query("SELECT * FROM dbo.audit_log WHERE invoice_id=? ORDER BY id", (invoice_id,))


def stats():
    return {r["status"]: r["n"] for r in query("SELECT status, COUNT(*) AS n FROM dbo.approvals GROUP BY status")}