# Building Diagnostics RAG Starter

A reusable retrieval-augmented generation (RAG) chatbot for building management
system (BMS) diagnostics. The starter combines deterministic database retrieval,
semantic search, grounded LLM generation, charts, citations, feedback, evaluation,
and PDF reporting.

## Architecture

- PostgreSQL supplies equipment, point, time-series, and fault-event data.
- Qdrant stores embedded equipment, point, summary, fault-context, and guidance documents.
- FastAPI exposes synchronous and streaming chat, fault, feedback, and report endpoints.
- The generation layer supports Anthropic and Gemini providers and verifies generated
  numeric claims against retrieved values.
- The React frontend provides chat, fault browsing, charts, citations, and report export.
- SQLite stores local feedback and evaluation runs.

## Configure

Requirements: Docker Desktop and, for local Python development, Python 3.11 with
[uv](https://docs.astral.sh/uv/).

```bash
cp config/.env.example config/.env
```

Fill in the PostgreSQL, SSH tunnel (if needed), and model-provider values in
`config/.env`. The template contains no working credentials. To use a different
building, update the database connection and adapt the schema queries and point-name
mapping described under [Customize for another building](#customize-for-another-building).

For host-side development:

```bash
uv sync
```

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

## Evaluate

The included evaluation harness exercises routing, retrieval, generation, numeric
grounding, decline behavior, charts, and latency. The supplied question files are
example fixtures tied to the sample schema and should be replaced for a new building.

```bash
# Offline unit tests
uv run pytest

# Lint
uv run ruff check .

# End-to-end evaluation; requires configured database and model access
docker compose --env-file config/.env run --rm backend python evaluation/run_eval.py
```

Evaluation artifacts are written below `evaluation/results/` and ignored by Git.

## Customize for another building

The reusable pipeline is already separated from the building-specific seams. Start
with these files:

1. `backend/building_diagnostics/db/queries.py` — map the source database schema.
2. `backend/building_diagnostics/retrieval/topics.py` — map user concepts to point names.
3. `backend/building_diagnostics/ingestion/chunks.py` — adapt equipment and point naming.
4. `backend/building_diagnostics/retrieval/rewriter.py` — adjust domain context if needed.
5. `evaluation/dev_questions.json` — replace sample questions and verified answers.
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
