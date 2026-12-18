"""Run one invoice through the real agents under tracing. Usage: python scripts/trace_demo.py INV-050
Registers idempotently, so an already-seeded invoice keeps its approval row."""
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.auditra.tracing.setup import init, flush  # noqa: E402

init()
from src.auditra.approval.jobs import Jobs  # noqa: E402

jobs = Jobs(workers=1)
job, _ = jobs.submit(sys.argv[1] if len(sys.argv) > 1 else "INV-050")
while jobs.get(job["id"])["state"] in ("queued", "running"):
    time.sleep(2)
print(jobs.get(job["id"]))
jobs.shutdown()
flush()
