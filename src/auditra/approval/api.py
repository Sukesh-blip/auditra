"""Approval gate HTTP API + review page. Run: uvicorn src.auditra.approval.api:app --port 8000"""
import pathlib

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from src.auditra.approval import store

app = FastAPI(title="Auditra approval gate")
UI = pathlib.Path(__file__).with_name("ui.html")


class Decision(BaseModel):
    action: str
    actor: str
    note: str | None = None


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def index():
    return UI.read_text(encoding="utf-8")


@app.get("/approvals")
def list_approvals(status: str | None = None):
    if status and status not in store.STATUSES:
        raise HTTPException(422, f"status must be one of {store.STATUSES}")
    sql = "SELECT * FROM dbo.approvals" + (" WHERE status=?" if status else "") + " ORDER BY invoice_id"
    return {"stats": store.stats(), "items": store.query(sql, (status,) if status else ())}


@app.get("/approvals/{invoice_id}")
def one(invoice_id: str):
    row = store.get(invoice_id)
    if not row:
        raise HTTPException(404, f"unknown invoice {invoice_id}")
    return {**row, "trail": store.trail(invoice_id)}


@app.post("/approvals/{invoice_id}/decision")
def decide(invoice_id: str, body: Decision):
    if not store.get(invoice_id):
        raise HTTPException(404, f"unknown invoice {invoice_id}")
    try:
        return store.decide(invoice_id, body.action.upper(), body.actor, body.note)
    except store.RuleError as e:
        raise HTTPException(409, str(e))


@app.post("/ingest")
def ingest(result: dict = Body(...)):
    """Put one pipeline result through the gate (idempotent)."""
    if "invoice_id" not in result:
        raise HTTPException(422, "result must contain invoice_id")
    return store.register(result)