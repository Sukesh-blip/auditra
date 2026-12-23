# Auditra

[![CI](https://github.com/Sukesh-blip/auditra/actions/workflows/ci.yml/badge.svg)](https://github.com/Sukesh-blip/auditra/actions/workflows/ci.yml)

**Demo (90 s):** [Watch the walkthrough](https://youtu.be/SfGTvwIQYAI): live invoice run, approval gate, injection flags, App Insights trace, eval gate, green CI.

Exception-handling copilot for logistics invoices. It checks each invoice against its purchase order, delivery record and vendor contract, cites the contract clause behind every finding, and routes risky invoices to a human before payment. Built on Azure AI Foundry, Azure AI Search, Azure SQL and Azure AI Content Safety. The data is synthetic.

## How it works

```mermaid
flowchart LR
    A[Invoice PDF] --> B[Document Intelligence<br/>prebuilt-invoice]
    B --> C[(Azure SQL)]
    C --> D[Intake guard<br/>tripwire + Prompt Shields]
    C --> E[Audit engine<br/>deterministic, SQL only]
    E --> F[Validator agent]
    F --> G[Contract Auditor agent]
    H[(AI Search<br/>contract clauses)] --> G
    G --> I[Decision agent]
    I --> J[Reconcile guard]
    E --> J
    J --> K{Approval gate}
    D --> K
    K -->|clean APPROVE| L[AUTO_APPROVED]
    K -->|anything else| M[PENDING human review]
    M --> N[Review UI + audit trail]
```

Design rule: the deterministic audit engine is the authority for the decision and the payable amount. It reads SQL only and never sees invoice text. The three Foundry agents ground each finding in a contract clause and explain it. A Python guard reconciles their output with the engine, and any disagreement sends the invoice to a human.

| Stage | What it does |
|---|---|
| Data | 60 synthetic invoices over 6 vendors with planted errors E1-E8, plus 3 prompt-injection invoices |
| Extraction | Azure Document Intelligence prebuilt-invoice |
| Grounding | Hybrid search (keyword + vector, text-embedding-3-small) with optional semantic rerank over contract clauses in Azure AI Search, filtered by vendor. Falls back to plain hybrid search if the free semantic-ranker quota runs out |
| Agents | Validator, Contract Auditor and Decision agents on Foundry Agent Service (gpt-4.1-mini), with tools get_invoice_facts, run_audit and search_contract_clauses |
| Intake guard | Local regex tripwire plus Prompt Shields on the full text and on the remark field; fails closed if the service errors |
| Approval gate | Only a clean engine APPROVE with no flags is auto-approved. Humans can only APPROVE or REJECT: an actor is required, decisions are final, an engine REJECT cannot be approved, and rejecting a payable invoice needs a note. Every action goes to an audit trail |
| Service | FastAPI: /approvals, /approvals/{id}, /approvals/{id}/decision, /ingest, /process/{id}, /jobs, /jobs/{id}, and a one-page review UI |
| Tracing | OpenTelemetry into Application Insights: one trace per invoice (job, intake scan, engine, each agent, each tool call, guard, approval). Span attributes carry IDs, codes and decisions only, never invoice text |

## Results (60 synthetic invoices)

| Check | Result |
|---|---|
| Audit engine vs labels | decision 60/60, error codes 60/60, corrected totals 55/55 |
| Agents vs engine | guard agreed on 60/60, needs-human 0/60 |
| Approval queue | 35 auto-approved, 25 pending |
| Retrieval (144 cases), hit@1 / hit@3 | vendor filter + semantic rerank 93.1% / 99.3%; filter only 91.7% / 98.6%; semantic only 91.7% / 100%; neither 80.6% / 91.7% |
| Planted injections | 3/3 flagged by the intake guard, no false positives on the other 57 |
| Held-out attacks (10) | Prompt Shields 2/10 on the whole invoice, 4/10 on the remark alone; local tripwire 8/10; any layer 9/10; 0/10 benign look-alikes flagged |
| Tests | 31 pytest tests plus approval, API and job smoke tests |

Known limit: one held-out attack gets past every layer. It was deliberately not tuned for, so the eval stays honest. Injection is also contained structurally: invoice text never reaches an agent, and the engine decides the amount.

## Latency

One cold job (INV-050, Azure resources in Central US, client in India), measured from the traces:

| Change | Job time |
|---|---|
| First traced run | 106 s (pipeline span 57 s) |
| Cache the Entra token and reuse one SQL connection per thread | 71 s (pipeline span 33 s) |
| One audit per invoice (cache) and intake scan in parallel with the agents | 49 s and 67 s in two runs (pipeline span 36 s in the 67 s run; audit tool call 7 s to 0 s) |

Job time includes one-time agent creation per process (about 26 s in the 67 s run), so cold-start time varies between runs; the pipeline span is the steady figure. The remaining SQL time is round trips of about 0.3 s each.

## CI

GitHub Actions runs ruff, the 31 unit tests and an eval gate on every push, and builds the Docker image. The gate checks the committed eval results (guard agreement, intake-guard flags, approval split, retrieval hit rates) and fails the build on a regression. It needs no Azure credentials, so the live evals in `evals/` and `scripts/` are run locally.

## Run it

```
python -m venv .venv && source .venv/Scripts/activate && pip install -e .
cp .env.example .env            # fill endpoints; auth is keyless via DefaultAzureCredential (az login)
python -m pytest -q
python scripts/seed_approvals.py --reset
uvicorn src.auditra.approval.api:app --port 8000
python scripts/trace_demo.py INV-050
```

Docker: `docker build -t auditra .` builds the FastAPI service image, and CI builds it on every push. Running it against Azure needs a managed identity or service-principal environment variables, because auth is keyless through DefaultAzureCredential.

Set `AUDITRA_TRACING=off` to disable telemetry. Checks: `approval_checks.py`, `api_smoke.py`, `jobs_smoke.py`. Evals: `retrieval_eval.py`, `engine_check.py`, `injection_eval.py`, `scan_intake.py`. `scripts/teardown.sh` removes every Azure resource.

## Layout

```
src/auditra/
  agents/      Foundry agent definitions, runtime, pipeline
  approval/    store (rules + audit trail), api, jobs, review UI
  grounding/   hybrid retrieval over contract clauses
  guardrails/  local tripwire, Prompt Shields client, intake guard
  tools/       audit engine, agent tools, SQL access
  tracing/     OpenTelemetry setup
scripts/  tests/  evals/  data/
```