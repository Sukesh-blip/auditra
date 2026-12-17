"""Job endpoint smoke test with a fake pipeline. Usage: python scripts/jobs_smoke.py"""
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import seed_approvals  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from src.auditra.approval import api, store  # noqa: E402
from src.auditra.approval.jobs import Jobs  # noqa: E402

results = {r["invoice_id"]: r for r in json.load(open(ROOT / "evals" / "pipeline_results.json", encoding="utf-8"))}


class Fake:
    def run(self, inv):
        time.sleep(1.0)
        if inv == "INV-999":
            raise RuntimeError("boom")
        return results[inv]

    def close(self):
        pass


fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += 0 if ok else 1


def wait(c, job_id, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        j = c.get(f"/jobs/{job_id}").json()
        if j["state"] in ("done", "failed"):
            return j
        time.sleep(0.3)
    return j


auto_id = next(i for i, r in results.items() if store.classify(r)["status"] == "AUTO_APPROVED")
pend_id = next(i for i, r in results.items() if store.classify(r)["status"] == "PENDING")
seed_approvals.seed(reset=True, skip=[auto_id, pend_id])

api.jobs = Jobs(pipeline=Fake())
c = TestClient(api.app)

r = c.post(f"/process/{pend_id}")
check("process -> 202 with job id", r.status_code == 202 and r.json()["state"] in ("queued", "running"))
r2 = c.post(f"/process/{pend_id}")
check("same invoice in flight returns the same job", r2.status_code == 202 and r2.json()["id"] == r.json()["id"])
j = wait(c, r.json()["id"])
check("job done and landed PENDING", j["state"] == "done" and j["approval_status"] == "PENDING")
check("approval row exists with audit trail",
      store.get(pend_id)["status"] == "PENDING" and [t["action"] for t in store.trail(pend_id)] == ["QUEUED"])
check("processed invoice is refused next time (409)", c.post(f"/process/{pend_id}").status_code == 409)

j = wait(c, c.post(f"/process/{auto_id}").json()["id"])
check("clean invoice lands AUTO_APPROVED", j["state"] == "done" and j["approval_status"] == "AUTO_APPROVED")

j = wait(c, c.post("/process/INV-999").json()["id"])
check("failing pipeline -> failed job with error", j["state"] == "failed" and "boom" in j["error"])
check("failed job left no approval row", store.get("INV-999") is None)

check("bad id -> 422", c.post("/process/foo").status_code == 422)
check("unknown job -> 404", c.get("/jobs/nope").status_code == 404)
check("jobs list has 3 jobs", len(c.get("/jobs").json()) == 3)

api.jobs.shutdown()
seed_approvals.seed(reset=True)
print("\nALL PASSED" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)