# Potential to Improve and Testing

> Where the current RAG workflow is strong, where it is brittle, and how to
> test a change before it ships. Complements the live query diagrams in
> [`29-query-flow-diagrams.md`](29-query-flow-diagrams.md) and the retrieval
> examples in [`11-retrieval-examples.md`](11-retrieval-examples.md).
>
> Intent is decided by **rules**, not the LLM (`Router._classify_intent` in
> `backend/building_diagnostics/retrieval/router.py`). Most of the improvement
> surface is therefore: better rules, better tests around those rules, and
> less reliance on a small synonym / cue list.

---

## 1. What is already tested

Three layers. They do not substitute for each other.

| Layer | Command | What it proves | Needs |
|---|---|---|---|
| Offline unit tests | `uv run pytest` | Guard, correlator, decline gate, chart payload, API contract, faulting-point resolver, eval scorer | No RDS / Qdrant / LLM |
| Retrieval eval | `docker exec building_diagnostics_dev python scripts/eval_retrieval.py` | Router path + retrieved facts vs `sql_expected` | RDS + Qdrant |
| End-to-end eval | `docker compose --env-file config/.env run --rm backend python evaluation/run_eval.py` | Routing, retrieval, generation, numeric grounding, decline, charts, latency | RDS + Qdrant + model keys |

Lint: `uv run ruff check .`

Question fixtures live in `evaluation/dev_questions.json` (core 40) and
`evaluation/expanded_tier1.json`. Categories match the six intents plus
I-don't-know and the three FDD calibration situations (conclusive /
suggestive / insufficient) from [`03-llm-boundary-and-charts.md`](03-llm-boundary-and-charts.md).

### Offline tests today

| File | Covers |
|---|---|
| `tests/test_guard.py` | Hallucination guard: grounded vs fabricated numbers, unit mismatch, decline-with-a-number |
| `tests/test_correlator.py` | First-deviation order, baseline exclusion, ties |
| `tests/test_decline_gate.py` | Semantic-path score floor (`DECLINE_SCORE`, default 0.65) |
| `tests/test_chart_builder.py` | Chart payload, no chart on decline, LTTB, FDD series order |
| `tests/test_api.py` | `/chat` contract, empty question, stream replace-after-guard |
| `tests/test_faulting_resolver.py` | Tag-overlap fallback for unlinked fault events |
| `tests/test_eval_scorer.py` | Numeric tolerance, unanswerable must decline |

Router unit tests live in `tests/test_router.py` (injected equipment index,
no DB). Dual-cue questions (FDD + exact timestamp, fault count + point value)
are covered there and in `tests/test_attachments.py`. Live retrieval is still
scored by `scripts/eval_retrieval.py`.

### 1.1 Two metrics the presence-only checks were missing

The eval harness scored *whether* the right thing came back, not *how well
ranked* it was, and only measured one half of the decline gate's confusion
matrix. Both gaps are closed as of this pass:

- **Ranked retrieval (`eval_retrieval.py`)** — `data_sufficient` /
  `data_partial` questions now report the rank of the `fault_context` doc
  among Qdrant hits (not just "present somewhere"), plus MRR / hit@1 / hit@3
  across the set. This is the axis that would have caught a verbose doc
  outranking the expected `point` / `fault_context` hit in
  [§2.2](#22-semantic-ranking-qdrant) before it needed a manual
  retrieval-examples read to notice.
- **Over-refusal rate (`structured_eval.py`)** — `I-don't-know precision`
  only measures recall of correct declines on the *insufficient* set; it
  cannot see the decline gate going too conservative and starting to decline
  *answerable* Tier-1 questions. Over-refusal rate is that missing half:
  `declined / answerable Tier-1`, target `<=5%`. Printed alongside the
  Section 5.2 block and folded into the run's `notes` (not a new DB column —
  the `evaluation_runs` schema stays the fixed Section 5.4 KPI set).

Neither of these existed until now; see the list in §4 for what is still
missing (CI gating, a feedback→eval flywheel, robustness/adversarial
questions, automated LLM-judge scoring, multi-turn coverage).

---

## 2. Highest-leverage improvements

Ordered by how much they affect wrong answers vs how much they cost.

### 2.1 Router coverage (intent is rules-only)

`_classify_intent` is a first-match if/elif over cue phrases and extracted
slots. That is cheap and deterministic, but:

- New phrasings miss (`"what's going on with the air handler"` needs the
  Gemini rewrite path, and only if confidence &lt; 0.5).
- Cue collisions: a word like `"why"` plus any equipment name becomes
  `fdd_fault_explain`, even when the user wanted a point value.
- `_METRIC_SYNONYMS` and `_FAULT_EXPLAIN_CUES` are small and building-tuned.
  A new point type or informal synonym is invisible until someone edits the
  lists.

**Improve:** add `tests/test_router.py` with a frozen fixture equipment index
(the `Router(equipment=..., floors=...)` constructor already supports this —
no DB). Cover: one question per intent, a rewrite-threshold miss, a
false-positive `"why"` + metric case, and multi-equipment mentions. Then
extend the synonym / cue tables against failures from
`eval_retrieval.py`, not by guesswork.

**Improve:** treat Gemini rewrite as a *second classifier pass* with a
recorded before/after intent, so you can see when the rewrite actually
changed the route.

### 2.2 Semantic ranking (Qdrant)

Daily `ts_summary` chunks are no longer ingested (they used to outnumber
`point` chunks ~28:1 and dominate unfiltered search). `doc_type` pre-filters
already keep routed paths on `equipment` / `point` / `fault_*` docs.
Residual risk is informal questions that land on the wrong intent, or
callers that search with no filter — `"supply air temperature"` is still
semantically close to return-air point text
([`11-retrieval-examples.md`](11-retrieval-examples.md)).

**Improve:** hybrid rank (payload filter + BM25 / name match on `dis`) or a
cross-encoder re-ranker on the top-k. Do not re-add daily summaries.

**Improve:** store the chunk `text` on the Qdrant payload. Today only the
vector and metadata FKs are upserted (`PointStruct(id, vector, payload)`).
Generation re-queries RDS for numbers. Persisting text would let FDD
prompts cite the ingested paragraph when the historian is slow, and would
make retrieval debugging visible in the Qdrant UI.

### 2.3 Query-time SQL vs ingest-time chunks

Live SQL is never written back to Qdrant. That is correct (Postgres stays
source of truth) but it means:

- Ingested fault-context numbers can go stale if the historian is
  backfilled and `pipeline/run.py` is not re-run.
- FDD generation always pays a second `window_summaries` call even though
  those stats were already computed at ingest.

**Improve:** version ingest (collection name + ingest timestamp in payload).
Re-ingest after historian loads. Optionally skip the generation-time SQL
when the payload window matches the live event window.

### 2.4 Latency

`llm.generate` is ~85–90% of wall-clock. Retrieval (route + RDS + Qdrant +
correlator) is a few seconds. A parallel RDS experiment was reverted (PR
#26) — one shared connection, so parallelism raced and did not help.

**Improve:** connection pool before retrying parallel dispatch. Chart
already builds *after* the answer streams; keep that. Concise FDD
(`GENERATION_CONCISE`) is the existing lever for the Sonnet call.

### 2.5 Building portability

The seams listed in the README (`queries.py`, `topics.py`, `chunks.py`,
`rewriter.py`, `dev_questions.json`) are the right list. What is still
brittle for a second building:

- Cue / synonym tables assume English HVAC slang and this site's names.
- Eval questions hard-code `AHU_1-0`, topic ids, and July 2025 windows.
- `DECLINE_SCORE` (0.65) was calibrated on this collection.

**Improve:** keep a *router unit fixture* per building (equipment names +
20 labelled questions) and refuse to call a building “ported” until
`eval_retrieval.py` on its set is green.

---

## 3. Testing a change — what to run

Match the blast radius.

| You changed | Run this |
|---|---|
| `router.py` cues, synonyms, time parsing | New `tests/test_router.py` (offline) + `scripts/eval_retrieval.py` (routing column) |
| `paths.py` / `queries.py` SQL | `eval_retrieval.py` on the affected category; add a `dev_questions.json` item with `sql_expected` |
| `chunks.py` / ingestion | Re-run `pipeline/run.py`, then `scripts/retrieval_examples.py` and compare to [`11`](11-retrieval-examples.md) |
| `search.py` filters | `eval_retrieval.py` FDD + equipment_info rows; one unfiltered vs filtered smoke |
| `guard.py` / prompts | `tests/test_guard.py` + `evaluation/run_eval.py` (grounding_ok) |
| `correlator.py` | `tests/test_correlator.py` + one FDD question in the e2e harness |
| `charts/builder.py` | `tests/test_chart_builder.py` |
| `api.py` streaming | `tests/test_api.py` |
| `EMBEDDING_MODEL` / `EMBEDDING_DIM` | New collection + re-ingest, then §6 A/B |

Retrieval-only (no LLM spend):

```bash
docker exec building_diagnostics_dev python scripts/eval_retrieval.py
docker exec building_diagnostics_dev python scripts/eval_retrieval.py evaluation/expanded_tier1.json
```

Full harness (LLM spend):

```bash
docker compose --env-file config/.env run --rm backend python evaluation/run_eval.py
```

A routing miss prints as `[·D]` or `[··]` in `eval_retrieval.py`. Fix the
**router** first; do not compensate by widening a SQL path.

---

## 4. Suggested tests that do not exist yet

Add these as the next offline files. All can use injected fakes (the
codebase already monkeypatches RDS/Qdrant in `test_chart_builder.py` and
`test_api.py`).

1. **`tests/test_router.py`** — exists. Frozen equipment `{ "ahu_1-0": 104, "vav_1-1": 105 }`.
   Dual-cue case `"why was SAT … at 09:58"` is primary FDD + `sensor_window`
   (all points on the unit ±12h, plus a chart) — not a single SAT sample.
2. **`tests/test_ingest_ids.py`** — `equipment_chunk` / `point_chunk` /
   `fault_context_chunk` produce stable UUID5s and the expected `doc_type`
   + FK payload keys. No Qdrant required.
3. **`tests/test_search_filters.py`** — mocked `query_points` is called with
   `doc_type=point` on a point lookup, never unfiltered.
4. **Eval set hygiene** — every new `dev_questions.json` item needs
   `category`, `sql_expected` (or a decline situation), and a one-line
   `notes` pointing at the topic / event. Questions without
   `sql_expected` cannot fail the retrieval column.

When adding an FDD question, include all three calibration situations
(see [`03`](03-llm-boundary-and-charts.md)). A system that is always
confident should score poorly on suggestive and insufficient items.

### 4.1 Eval gaps vs. standard RAG-eval practice

Ranked retrieval and over-refusal ([§1.1](#11-two-metrics-the-presence-only-checks-were-missing)),
the feedback flywheel, and a paraphrase set are closed. Still open, roughly in
order of leverage:

- **CI gating.** There is no CI workflow in the repo — evals run manually via
  `docker exec`. `eval_retrieval.py` costs no LLM spend and should run on
  every PR touching `router.py` / `search.py` / `paths.py`, blocking merge
  below a routing/retrieval-accuracy floor. `structured_eval.py` is a
  scheduled job (nightly/weekly), diffed against the previous run's KPIs.
- **Adversarial / off-topic set.** The paraphrase set below covers informal
  *in-domain* phrasing; still nothing off-topic, out-of-scope, or aimed at
  prompt-injecting the Gemini rewrite path.
- **Faithfulness beyond numbers.** `guard.py` checks ungrounded *numbers*;
  qualitative claims in FDD explanations (a stated root cause, a described
  mechanism) aren't checked against `retrieved_docs` at all.
- **Automated LLM-judge for Tier 2.** Root-cause accuracy and retrieval
  precision are manual (§3 "MANUAL / LLM-JUDGE METRICS"). Fine at 46/241
  questions; won't scale as the set grows from the flywheel below. Keep a
  human spot-check for calibration even after automating.

Closed this pass:

- **Feedback → eval flywheel — `scripts/harvest_feedback.py`.** Pulls
  "wrong" / "partial" ratings out of the local `feedback` table into
  `evaluation/feedback_candidates.json` as `needs_triage` items. Deliberately
  half-manual: a negative rating has no `category` / `sql_expected` /
  `ground_truth` attached, so a human still writes the real
  `dev_questions.json` fixture and marks the candidate `promoted` or
  `rejected`. Run it periodically (e.g. weekly, alongside `structured_eval.py`).
- **Robustness / paraphrase set — `evaluation/robustness_paraphrase.json`.**
  15 items, each rewording one `dev_questions.json` fact the way an informal
  user would ask it (avoiding the exact phrases in `_METRIC_SYNONYMS` /
  `_FAULT_EXPLAIN_CUES` / `_STATS_CUES` / `_FAULT_LOOKUP_CUES` / `_CHART_CUES`),
  plus the `"why" + metric` cue-collision case from
  [§2.1](#21-router-coverage-intent-is-rules-only). Score it with
  `eval_retrieval.py evaluation/robustness_paraphrase.json` — it is
  diagnostic (expect some misses on first run; each miss names the specific
  cue/synonym table to extend), not a merge gate until the router has been
  tuned against it once.
- **Multi-turn — chart-offer only.** `ChatRequest.history` is read for one
  follow-up: after an FDD / why answer the assistant asks whether the user
  wants graphs of every sensor on that equipment. A short yes re-retrieves
  the prior why question with `wants_chart=True` and plots all topics; a
  short no skips the plot. History is not used for general conversational
  retrieval or generation — a second diagnostic question still routes from
  that turn's text alone. A broader multi-turn eval stays parked until
  context-aware retrieval exists.

---

## 5. What not to “improve”

- Do not write live query-time SQL into Qdrant. The vector store is a
  derived cache; numbers the model may state come from `grounded_values`.
- Do not replace `_classify_intent` with an LLM classifier as the *first*
  hop. The rules path is ~1 ms and is why high-confidence questions skip
  Gemini. An LLM router belongs only behind `needs_rewrite`.
- Do not re-introduce parallel RDS on the single shared connection.
- Do not point a new embedding model at an existing Qdrant collection.
  Vectors are not interchangeable across models or dimensions. Use a new
  `QDRANT_COLLECTION` and re-ingest.

---

## 6. Embedding-model A/B (does retrieval change?)

MiniLM-L6-v2 is a general similarity model. BGE-small is trained for
retrieval — the job Qdrant is doing. fastembed already ships both. Keep
cosine + L2-normalised vectors (`encoder.py`).

| | Current | Suggested first swap | If that is still weak |
|---|---|---|---|
| Model | `all-MiniLM-L6-v2` | `BAAI/bge-small-en-v1.5` | `BAAI/bge-base-en-v1.5` |
| Dim | 384 | 384 | 768 |
| Context | 256 tokens | 512 tokens | 512 tokens |
| Size | ~90 MB | ~67 MB | ~210 MB |
| Fit | Fast, general STS | Retrieval-tuned, same storage | Better ranking, 2× vector size |

BGE-small also doubles the context window. MiniLM cuts at 256 tokens, so
longer `fault_context` / equipment chunks can already be truncated.

Settings (`config/.env`):

```text
EMBEDDING_MODEL=all-MiniLM-L6-v2    # or BAAI/bge-small-en-v1.5
EMBEDDING_DIM=384                   # 768 only for bge-base
QDRANT_COLLECTION=building_diagnostics_knowledge_dev
```

`encoder.py` prefixes `sentence-transformers/` when the name has no `/`.
BGE names must be the full `BAAI/...` id. `ensure_collection` creates the
collection at `EMBEDDING_DIM` if it does not exist — it will **not**
resize an existing 384-dim collection.

### What can change vs what cannot

A new encoder only affects **Qdrant** paths:

| Path | Uses Qdrant? | Expect a score change? |
|---|---|---|
| `point_value` / `stats` / `setpoint_compliance` / `fault_lookup` | No (SQL) | No — router + SQL unchanged |
| `equipment_info` | Yes | Yes — ranking and `DECLINE_SCORE` hits |
| `fdd_fault_explain` | Yes (fault_context by `fault_id`, plus semantic fallback) | Exact `fault_id` filter is stable; fallback ranking can move |
| Unfiltered `scripts/retrieval_examples.py` | Yes | Yes — ranking among `point` / `equipment` / `fault_*` docs |

Routing accuracy in `eval_retrieval.py` should stay flat. If it moves, the
embedding swap is not the cause — check the router.

### Procedure (keep MiniLM as the baseline collection)

Do **not** overwrite the live collection. Run BGE into a sibling name.

```bash
# 1) Baseline (current MiniLM collection) — save the printout
docker exec building_diagnostics_dev python scripts/eval_retrieval.py \
  | tee evaluation/results/retrieval_minilm.txt
docker exec building_diagnostics_dev python scripts/retrieval_examples.py \
  | tee evaluation/results/examples_minilm.md

# 2) Candidate — new collection, same dim for bge-small
#    In config/.env (or the compose env):
#      EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
#      EMBEDDING_DIM=384
#      QDRANT_COLLECTION=building_diagnostics_knowledge_bge_small
docker compose --env-file config/.env run --rm backend python pipeline/run.py

# 3) Same two scripts against the new collection
docker exec building_diagnostics_dev python scripts/eval_retrieval.py \
  | tee evaluation/results/retrieval_bge_small.txt
docker exec building_diagnostics_dev python scripts/retrieval_examples.py \
  | tee evaluation/results/examples_bge_small.md
```

For `bge-base` set `EMBEDDING_DIM=768` and a third collection name
(`…_bge_base`). Re-ingest again. Query and ingest **must** use the same
model + dim.

Restart the backend after changing env so `get_encoder` (process singleton)
and the Qdrant client pick up the new settings. The first embed downloads
the ONNX weights into the model-cache volume.

### How to tell if anything changed

Compare, in this order:

1. **`eval_retrieval.py` overall retrieval %**  
   Look at `equipment_info`, `data_sufficient`, `data_partial`,
   `data_insufficient`. SQL categories (`point_value`, `stats`,
   `fault_count`) are the control group — they should match MiniLM
   line-for-line. A movement there means the run is not a clean A/B.

2. **`retrieval_examples.py` top-3**  
   The known MiniLM miss: `"supply air temperature on AHU_1-0"` can still
   rank `Ret_airtemp` above `Disc_airtemp` ([`11`](11-retrieval-examples.md)).
   Record whether BGE puts the SAT **point** or the correct `dis` in the
   top 3. Also check `"explain the AHU-1 supply air temperature fault"`
   still returns `fault_context` / `ahu_0001`.

3. **Cosine scores and `DECLINE_SCORE`**  
   BGE score magnitudes are not the same as MiniLM. A 0.65 floor that was
   calibrated on MiniLM can over- or under-decline on BGE. If
   `equipment_info` suddenly declines (or stops declining), sweep
   `DECLINE_SCORE` on the candidate collection; do not keep 0.65 by habit.

4. **Latency spans** (`embed` + `qdrant.search` in `ChatResponse.timings`
   or `scripts/latency_probe.py`)  
   Expect BGE-small ≈ MiniLM (same 384-dim storage). BGE-base is larger
   to load and to search. LLM time still dominates wall-clock; only
   treat embed latency as a reason to reject if it is several times slower.

5. **Optional e2e** — `evaluation/run_eval.py` once the retrieval column
   is better or equal. Grounding / generation quality should not move
   unless FDD started retrieving a different `fault_id`.

**Ship the swap only if** (a) SQL control categories are unchanged, (b)
semantic / FDD retrieval is ≥ MiniLM, (c) the SAT ranking example is no
worse, and (d) `DECLINE_SCORE` has been re-checked on that collection.
Otherwise keep MiniLM.

---

## Pointers

- Router / paths / search: `backend/building_diagnostics/retrieval/`
- Chunk builders + upsert: `backend/building_diagnostics/ingestion/`
- Guard + generation: `backend/building_diagnostics/generation/`
- Offline tests: `tests/`
- Retrieval scorer: `scripts/eval_retrieval.py`
- Full eval: `evaluation/run_eval.py` → `scripts/structured_eval.py`
- Paraphrase / router-robustness set: `evaluation/robustness_paraphrase.json` (§4.1)
- Feedback → eval triage queue: `scripts/harvest_feedback.py` → `evaluation/feedback_candidates.json` (§4.1)
- Query-time diagrams: [`29-query-flow-diagrams.md`](29-query-flow-diagrams.md)
- Collection contents / ranking note: [`11-retrieval-examples.md`](11-retrieval-examples.md)
- Embedding A/B: §6; encoder in `backend/building_diagnostics/embeddings/encoder.py`
