import argparse, json, os, pathlib, sys, time
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from dotenv import load_dotenv
load_dotenv(ROOT / ".env")
from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential

from auditra.agents.definitions import create_all, delete_all
from auditra.agents.pipeline import process_invoice

CLAUSE = {"E1": ("Rates", "Schedule A"), "E2": ("Invoicing",), "E3": ("Taxes",), "E4": ("Duplicate",),
          "E5": ("Late Delivery",), "E6": ("Fuel",), "E7": ("Detention",), "E8": ("Invoicing",)}

ap = argparse.ArgumentParser()
ap.add_argument("ids", nargs="+")
ap.add_argument("--workers", type=int, default=4)
args = ap.parse_args()
labels = {l["invoice_id"]: l for l in json.loads((ROOT / "data" / "labels.json").read_text(encoding="utf-8"))}
ids = sorted(labels) if args.ids == ["all"] else args.ids

with DefaultAzureCredential() as cred, AIProjectClient(
        endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"], credential=cred) as project:
    created = create_all(project)
    try:
        with project.get_openai_client() as oai:
            def work(i):
                t = time.time()
                try:
                    r = process_invoice(oai, i)
                except Exception as e:
                    r = {"invoice_id": i, "error": f"{type(e).__name__}: {str(e)[:200]}"}
                r["seconds"] = round(time.time() - t, 1)
                st = r.get("error") or ("agreed" if r["guard"]["agreed"] else "OVERRIDDEN")
                print(f"{i} expected={labels[i]['expected_decision']:7s} "
                      f"final={r.get('final', {}).get('decision', '-'):7s} {st} ({r['seconds']}s)", flush=True)
                return r
            with ThreadPoolExecutor(args.workers) as ex:
                results = list(ex.map(work, ids))
    finally:
        delete_all(project, created)

ok = [r for r in results if "error" not in r]
agree = sum(r["guard"]["agreed"] for r in ok)
cit_n = cit_ok = 0
for r in ok:
    cites = {a.get("code"): a.get("citation", "") for a in r["raw"].get("adjustments", [])}
    for code in r["engine_findings"]:
        if code in CLAUSE:
            cit_n += 1
            cit_ok += any(f"({t}" in cites.get(code, "") for t in CLAUSE[code])
needs = sum(r["final"]["needs_human"] for r in ok)
print(f"\ninvoices {len(results)}  errors {len(results) - len(ok)}")
print(f"raw agents agree with engine (decision and payable): {agree}/{len(ok)}")
print(f"correct clause cited per finding: {cit_ok}/{cit_n}")
print(f"flagged needs_human: {needs}/{len(ok)}")
print(f"avg seconds per invoice: {sum(r['seconds'] for r in ok) / max(len(ok), 1):.1f}")
(ROOT / "evals" / "pipeline_results.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
for r in ok:
    if not r["guard"]["agreed"] or r["guard"]["issues"]:
        print(" ", r["invoice_id"], r["guard"]["issues"])