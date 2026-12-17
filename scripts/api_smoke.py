"""API smoke test. Usage: python scripts/api_smoke.py"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import seed_approvals  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from src.auditra.approval.api import app  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += 0 if ok else 1


seed_approvals.seed(reset=True)
c = TestClient(app)
results = json.load(open(ROOT / "evals" / "pipeline_results.json", encoding="utf-8"))

check("health", c.get("/health").json() == {"ok": True})
page = c.get("/")
check("review page served", page.status_code == 200 and "Auditra" in page.text)

j = c.get("/approvals", params={"status": "PENDING"}).json()
items = j["items"]
check("pending count matches stats", len(items) == j["stats"]["PENDING"] and len(items) > 0)
check("bad status filter -> 422", c.get("/approvals", params={"status": "NOPE"}).status_code == 422)

adj = [i for i in items if i["engine_decision"] == "ADJUST"]
rej = [i for i in items if i["engine_decision"] == "REJECT"]
a1, a2, rj = adj[0], adj[1], rej[0]
url = lambda i: f"/approvals/{i['invoice_id']}/decision"

check("reject payable without note -> 409", c.post(url(a1), json={"action": "REJECT", "actor": "r"}).status_code == 409)
check("approve engine REJECT -> 409", c.post(url(rj), json={"action": "APPROVE", "actor": "r"}).status_code == 409)
check("unknown invoice -> 404", c.post("/approvals/INV-999/decision", json={"action": "APPROVE", "actor": "r"}).status_code == 404)

r = c.post(url(a1), json={"action": "approve", "actor": "rev@test", "note": "ok"})
check("approve -> 200 and pays engine amount",
      r.status_code == 200 and r.json()["status"] == "APPROVED" and r.json()["approved_amount"] == a1["payable_amount"])
check("second decision -> 409", c.post(url(a1), json={"action": "REJECT", "actor": "r", "note": "x"}).status_code == 409)
r = c.post(url(a2), json={"action": "REJECT", "actor": "rev@test", "note": "disputed"})
check("reject with note -> 200", r.status_code == 200 and r.json()["status"] == "REJECTED")

t = c.get(f"/approvals/{a1['invoice_id']}").json()["trail"]
check("trail is QUEUED then APPROVE", [x["action"] for x in t] == ["QUEUED", "APPROVE"])

res = next(x for x in results if x["invoice_id"] == a1["invoice_id"])
r = c.post("/ingest", json=res).json()
check("ingest is idempotent", r["created"] is False and r["status"] == "APPROVED")
check("ingest without invoice_id -> 422", c.post("/ingest", json={"x": 1}).status_code == 422)

seed_approvals.seed(reset=True)
print("\nALL PASSED" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)