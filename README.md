# Building Diagnostics RAG Starter

A reusable retrieval-augmented generation (RAG) chatbot for building management
system (BMS) diagnostics. The starter combines deterministic database retrieval,
semantic search, grounded LLM generation, charts, citations, feedback, evaluation,
and PDF reporting.

## Architecture

- PostgreSQL supplies equipment, point, time-series, and fault-event data.
- Qdrant stores embedded equipment, point, fault-context, and guidance documents.
- FastAPI exposes synchronous and streaming chat, fault, feedback, and report endpoints.
- The generation layer supports Anthropic and Gemini providers and verifies generated
  numeric claims against retrieved values.
- The React frontend provides chat, fault browsing, charts, citations, and report export.
- SQLite stores local feedback and evaluation runs.

## Configure

Requirements: Docker Desktop and, for local Python development, Python 3.11 with
[uv](https://docs.astral.sh/uv/) (fast Python package runner used instead of bare
`pip` / `venv`).

Install `uv` if needed:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then from the repo root:

```bash
cp config/.env.example config/.env
uv sync
```

`uv sync` creates `.venv` from `uv.lock`. Use `uv run …` to execute scripts with
those dependencies, for example:

```bash
uv run python scripts/test_connections.py
uv run pytest
```

Fill in the PostgreSQL, SSH tunnel (if needed), and model-provider values in
`config/.env`. The template contains no working credentials. To use a different
building, update the database connection and adapt the schema queries and point-name
mapping described under [Customize for another building](#customize-for-another-building).

## Run

Start the local stack:

```bash
docker compose --env-file config/.env up -d --build
```

If the database is available only through a bastion host, enable the development
profile:

```bash
docker compose --env-file config/.env --profile dev up -d --build
```

Build the Qdrant knowledge base:

```bash
docker compose --env-file config/.env run --rm backend python pipeline/run.py
```

The UI runs at `http://localhost:3000`, the API at `http://localhost:8000`, and
Qdrant at `http://localhost:6333`.

Health check:

```bash
curl -s http://localhost:8000/health
```

## Local property database (optional)

To run without the RDS bastion tunnel, export one property into a local Postgres
container (~2 weeks of timeseries for the sample building is typically well under
500 MB). Export needs the SSH tunnel and RDS settings in `config/.env`
(`localhost:5432`); import uses Docker on `localhost:5433`.

What each step does:

| Command | Purpose |
|---------|---------|
| `export_property_local.py --list-properties` | Connects to RDS and prints each property’s UUID, name (`user_defined_name`), group, and equipment count. |
| `export_property_local.py --property-id <uuid>` | Downloads that property’s equipment, topics, faults, tags, and time-bounded `data` rows into `data/local_property/` (CSV + manifest). Aborts if estimated size exceeds `--max-mb` (default 500). |
| `docker compose --profile local up -d local-db` | Starts a local Postgres 16 container on `localhost:5433` (user/password `bas_local`, database `bas_data`). |
| `import_property_local.py` | Creates tables from the export manifest and loads the CSV dump into that local Postgres. |
| `sync_local_db_to_csv.py` | Writes local-db (including any new tables / pgAdmin edits) back into `data/local_property/` CSVs + `manifest.json`. |
| `test_connections.py` | Pings Postgres and Qdrant using current `config/.env` — confirms the app can reach the DB you pointed it at. |

With `uv`:

```bash
# 1) Download one property from RDS (tunnel must be up)
uv run python scripts/export_property_local.py --list-properties
uv run python scripts/export_property_local.py --property-id <uuid>
# optional: --from YYYY-MM-DD --to YYYY-MM-DD --max-mb 500

# 2) Start local Postgres and load the dump
docker compose --profile local up -d local-db
uv run python scripts/import_property_local.py

# 3) Point the app at local DB (see config/.env.local.example)
#    DB_HOST=localhost  DB_PORT=5433  DB_USER=bas_local
#    DB_PASSWORD=bas_local  DB_SSLMODE=disable
uv run python scripts/test_connections.py

# 4) After editing local-db (pgAdmin / SQL) — push DB → CSVs + manifest
uv run python scripts/sync_local_db_to_csv.py
```

Or with an activated Conda / venv (after `pip install -e .`):

```bash
# List property UUIDs on RDS
python scripts/export_property_local.py --list-properties

# Download one property → data/local_property/
python scripts/export_property_local.py --property-id <uuid>

# Start empty local Postgres on port 5433
docker compose --profile local up -d local-db

# Load the dump into local Postgres
python scripts/import_property_local.py

# After switching DB_* to localhost:5433 — verify connectivity
python scripts/test_connections.py

# After editing local-db in pgAdmin (rows or new tables) — refresh CSVs + manifest
python scripts/sync_local_db_to_csv.py
```

### Syncing local-db back to CSVs

`scripts/sync_local_db_to_csv.py` is the reverse of import: it reads the running
**local-db** on `localhost:5433` and overwrites `data/local_property/*.csv` plus
`manifest.json`.

Use it when you have changed local Postgres (edit rows, add columns, or create
new tables in pgAdmin) and want the on-disk dump to match so you can share the
folder or re-import later.

```bash
docker compose --profile local up -d local-db
python scripts/sync_local_db_to_csv.py
# or: uv run python scripts/sync_local_db_to_csv.py
```

What it does:

- Exports **every** public base table (known app tables first, then any extras you added)
- Rebuilds each table’s `CREATE TABLE` SQL and primary keys in the manifest
- Removes stale CSVs for tables that no longer exist (unless `--keep-stale-csvs`)
- Does **not** talk to RDS; does **not** change the Docker volume by itself

Round-trip:

```text
RDS export → import → edit in pgAdmin → sync_local_db_to_csv → import (optional reload)
```

Note: new tables are preserved in the dump/import loop, but the chat agent only
queries them if you also update application code (e.g. `queries.py`).

After step 3 you can stop the SSH tunnel. Re-run Qdrant ingestion against the
local DB if needed:

```bash
uv run python pipeline/run.py
# or: python pipeline/run.py
# or: docker compose --env-file config/.env run --rm backend python pipeline/run.py
```

## Evaluate

The included evaluation harness exercises routing, retrieval, generation, numeric
grounding, decline behavior, charts, and latency. Three layers, run in order of
cost — each proves something the others don't:

| Layer | Command | Needs | Cost |
|---|---|---|---|
| Offline unit tests | `uv run pytest` | Nothing (mocks RDS/Qdrant) | Free |
| Retrieval-only eval | `docker exec building_diagnostics_dev python scripts/eval_retrieval.py` | RDS + Qdrant | Free (no LLM call) |
| End-to-end eval | `docker compose --env-file config/.env run --rm backend python evaluation/run_eval.py` | RDS + Qdrant + model keys | Costs LLM spend |

```bash
# Offline unit tests
uv run pytest

# Lint
uv run ruff check .

# Retrieval-only: routing + retrieved facts vs sql_expected, no LLM cost.
# Add a path argument to score a different question file (see below).
docker exec building_diagnostics_dev python scripts/eval_retrieval.py
docker exec building_diagnostics_dev python scripts/eval_retrieval.py evaluation/expanded_tier1.json
docker exec building_diagnostics_dev python scripts/eval_retrieval.py evaluation/robustness_paraphrase.json

# End-to-end: routing, retrieval, generation, grounding, decline, charts, latency.
# Delegates to scripts/structured_eval.py; requires configured database and model access.
docker compose --env-file config/.env run --rm backend python evaluation/run_eval.py
```

Question fixtures, all tied to the sample schema (replace for a new building — see
below):

| File | Purpose |
|---|---|
| `evaluation/dev_questions.json` | Core hand-curated set (40 questions, all six intents + decline + Tier-2 FDD calibration) |
| `evaluation/expanded_tier1.json` | Larger, self-generated Tier-1 set for routing/decline statistics at scale |
| `evaluation/robustness_paraphrase.json` | Informal paraphrases of core-set questions, to catch router cue/synonym gaps before a real user hits them (diagnostic, not a pass/fail gate) |

Evaluation artifacts are written below `evaluation/results/` and ignored by Git.

### Feedback → eval flywheel

Thumbs-down / partial ratings from the chat UI are recorded locally (see
[Architecture](#architecture)) but don't become regression tests on their own —
run the harvester periodically to pull them into a triage queue, then hand-write
the ones that are real misses into `dev_questions.json`:

```bash
uv run python scripts/harvest_feedback.py
```

This writes `evaluation/feedback_candidates.json` with each new negative rating
marked `needs_triage`; mark each one `promoted` or `rejected` once you've acted on
it. See [`docs/30-potential-to-improve-and-testing.md`](docs/30-potential-to-improve-and-testing.md)
for the full evaluation methodology, including metrics still on the roadmap
(CI gating, an adversarial/off-topic question set, automated LLM-judge scoring).

## Customize for another building

The reusable pipeline is already separated from the building-specific seams. Start
with these files:

1. `backend/building_diagnostics/db/queries.py` — map the source database schema.
2. `backend/building_diagnostics/retrieval/topics.py` — map user concepts to point names.
3. `backend/building_diagnostics/ingestion/chunks.py` — adapt equipment and point naming.
4. `backend/building_diagnostics/retrieval/rewriter.py` — adjust domain context if needed.
5. `evaluation/dev_questions.json` — replace sample questions and verified answers
   (and `evaluation/robustness_paraphrase.json`, which paraphrases it).
6. `frontend/src/mocks/` — replace or remove sample UI data.

Then choose new `DB_NAME`, `QDRANT_COLLECTION`, and `FEEDBACK_DB_PATH` values in
`config/.env`, rerun ingestion, and verify the new evaluation set.

## Repository layout

```text
backend/building_diagnostics/
  retrieval/   routing, query paths, semantic search, correlation, rewriting
  generation/  prompts, provider orchestration, streaming, grounding guard
  db/          PostgreSQL connection and read queries
  ingestion/   Qdrant document builders and ingestion pipeline
  charts/      deterministic chart-payload generation
  feedback/    local feedback and evaluation persistence
  report/      HTML and PDF report generation
  api.py       FastAPI application
pipeline/      ingestion entrypoint
evaluation/    evaluation datasets and runner
scripts/       smoke tests and diagnostic utilities
tests/         offline unit tests
frontend/      React application
config/        environment template
docs/          reusable architecture and schema notes
```

## Security

Never commit `config/.env`, private keys, database exports, or generated evaluation
results. Use a read-only database account for retrieval workloads and rotate any
credential that may have been exposed.
