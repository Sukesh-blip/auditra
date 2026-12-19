"""Background jobs: run the three agents on one invoice, then put the result through the approval gate."""
import contextvars
import datetime as dt
import os
import pathlib
import re
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from opentelemetry import trace

from src.auditra.approval import store

_tr = trace.get_tracer("auditra")

ROOT = pathlib.Path(__file__).resolve().parents[3]
ID_RE = re.compile(r"^INV-\d{3,6}$")


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


class Pipeline:
    """One Foundry session for the whole process: agents are created on first use and deleted on close."""

    def __init__(self):
        self._lock = threading.Lock()
        self._ready = False
        self._cred = self._project = self._oai = None
        self._created = []

    def _open(self):
        with self._lock:
            if self._ready:
                return
            src = str(ROOT / "src")
            if src not in sys.path:
                sys.path.insert(0, src)
            from dotenv import load_dotenv
            load_dotenv(ROOT / ".env")
            from azure.ai.projects import AIProjectClient
            from azure.identity import DefaultAzureCredential
            from auditra.agents.definitions import create_all

            self._cred = DefaultAzureCredential()
            self._project = AIProjectClient(endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"], credential=self._cred)
            try:
                self._created = create_all(self._project)
                self._oai = self._project.get_openai_client()
            except Exception:
                self._close_clients()
                raise
            self._ready = True

    def run(self, invoice_id):
        self._open()
        from auditra.agents.pipeline import process_invoice
        return process_invoice(self._oai, invoice_id)

    def _close_clients(self):
        for c in (self._oai, self._project, self._cred):
            try:
                c and c.close()
            except Exception:
                pass
        self._oai = self._project = self._cred = None

    def close(self):
        with self._lock:
            if not self._ready:
                return
            from auditra.agents.definitions import delete_all
            delete_all(self._project, self._created)
            self._close_clients()
            self._ready = False


def default_intake(invoice_id):
    from src.auditra.guardrails.intake import scan_invoice_id
    return scan_invoice_id(invoice_id)


class Jobs:
    def __init__(self, workers=2, pipeline=None, intake=None):
        self._pool = ThreadPoolExecutor(workers, thread_name_prefix="job")
        self._pipe = pipeline or Pipeline()
        self._intake = intake or default_intake
        self._io = ThreadPoolExecutor(2, thread_name_prefix="intake")
        self._jobs = {}
        self._lock = threading.Lock()

    def submit(self, invoice_id):
        """Returns (job, is_new). An invoice already queued or running returns its existing job."""
        if not ID_RE.match(invoice_id):
            raise ValueError("invoice id must look like INV-001")
        with self._lock:
            for j in self._jobs.values():
                if j["invoice_id"] == invoice_id and j["state"] in ("queued", "running"):
                    return self._public(j), False
            job = {"id": uuid.uuid4().hex[:12], "invoice_id": invoice_id, "state": "queued",
                   "submitted_at": _now(), "started_at": None, "finished_at": None,
                   "seconds": None, "approval_status": None, "error": None}
            self._jobs[job["id"]] = job
            out = self._public(job)
        self._pool.submit(self._work, job["id"])
        return out, True

    def get(self, job_id):
        with self._lock:
            j = self._jobs.get(job_id)
            return self._public(j) if j else None

    def all(self):
        with self._lock:
            return [self._public(j) for j in self._jobs.values()]

    @staticmethod
    def _public(j):
        return {k: v for k, v in j.items() if not k.startswith("_")}

    def _set(self, job_id, **kw):
        with self._lock:
            self._jobs[job_id].update(kw)

    def _work(self, job_id):
        with _tr.start_as_current_span("job.process") as sp:
            sp.set_attribute("auditra.invoice_id", self._jobs[job_id]["invoice_id"])
            self._work_inner(job_id)
            sp.set_attribute("auditra.job_state", self._jobs[job_id]["state"])
            if self._jobs[job_id].get("approval_status"):
                sp.set_attribute("auditra.approval_status", self._jobs[job_id]["approval_status"])

    def _scan(self, inv):
        with _tr.start_as_current_span("intake.scan") as isp:
            ig = self._intake(inv)
            isp.set_attribute("auditra.intake_flagged", bool(ig.get("flagged")))
            return ig

    def _work_inner(self, job_id):
        inv = self._jobs[job_id]["invoice_id"]
        t0 = time.time()
        self._set(job_id, state="running", started_at=_now())
        try:
            ifut = self._io.submit(contextvars.copy_context().run, self._scan, inv)
            r = self._pipe.run(inv)
            if "error" in r:
                raise RuntimeError(r["error"])
            try:
                ig = ifut.result()
            except Exception as e:
                ig = {"flagged": True, "reasons": [f"intake scan failed, fail closed: {type(e).__name__}"]}
            with _tr.start_as_current_span("approval.register") as rsp:
                a = store.register({**r, "intake_guard": ig})
                rsp.set_attribute("auditra.approval_status", a["status"])
            self._set(job_id, state="done", approval_status=a["status"])
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._set(job_id, state="failed", error=f"{type(e).__name__}: {str(e)[:300]}")
        finally:
            self._set(job_id, finished_at=_now(), seconds=round(time.time() - t0, 1))

    def shutdown(self):
        self._pool.shutdown(wait=True, cancel_futures=True)  # running jobs finish; queued ones are dropped
        self._pipe.close()
        self._io.shutdown(wait=True)