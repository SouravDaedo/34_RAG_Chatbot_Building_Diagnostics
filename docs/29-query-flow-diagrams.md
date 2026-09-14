# Query Flow Diagrams (start-to-finish, per query type)

> What actually happens inside Building Diagnostics Assistant for each kind of question — every call, in
> order, which datastore it hits (RDS / Qdrant / Anthropic / Gemini), which model,
> and where the latency spans (`building_diagnostics.obs`) are measured. Diagrams are Mermaid.
>
> **Sequential, not parallel.** Retrieval steps run in order on the shared
> read-only RDS connection. A parallel-dispatch experiment (PR #26) was explored
> and **reverted** — the two RDS tasks serialise on the single connection so it
> gained little and introduced connection races (see the PR review). The diagrams
> below reflect the current sequential design.

## Legend

| Symbol | Meaning |
|---|---|
| 🟦 RDS | PostgreSQL query (`building_diagnostics.db.queries`, one shared read-only connection) |
| 🟪 Qdrant | vector search (`building_diagnostics.retrieval.search`) |
| 🟧 LLM | Anthropic (Sonnet 4.6 FDD / Haiku 4.5 narration) or Gemini (rewriter) |
| ⏱ `label` | an `building_diagnostics.obs` latency span recorded at that step |

---

## 1. Master pipeline (all questions)

```mermaid
flowchart TD
    Q["Question (POST /chat or /chat/stream)"] --> RT

    subgraph RETRIEVE["retrieve()  ⏱ retrieve"]
        RT["Router.route()  ⏱ route<br/>(rules-first: equipment[all mentions], metric,<br/>fault_phrase, time, aggregation, wants_chart)<br/>→ Intent + confidence + needs_rewrite"]
        RT -->|"needs_rewrite<br/>(UNKNOWN or conf < 0.5)"| RW["rewriter.rewrite()  ⏱ rewrite<br/>🟧 Gemini flash-lite → re-route  ⏱ route.rewritten<br/>(keep only if conf ≥ original)"]
        RT -->|confident| DISP
        RW --> DISP{"dispatch by Intent"}
        DISP --> P1["point_value"]
        DISP --> P2["stats"]
        DISP --> P3["setpoint_compliance"]
        DISP --> P4["fault_lookup"]
        DISP --> P5["fdd_fault_explain"]
        DISP --> P6["equipment_info"]
        P1 & P2 & P3 & P4 & P5 & P6 --> RES["RetrievalResult<br/>(sufficiency, citations, grounded_values)  ⏱ path.&lt;intent&gt;"]
    end

    RES --> SUFF{"sufficiency<br/>== DECLINE?"}
    SUFF -->|yes| DEC["structured 'I don't know'<br/>(no LLM call)"]
    SUFF -->|no| GEN

    subgraph GENERATE["generate() / generate_stream()  ⏱ generate"]
        GEN["build prompt (per intent)"] --> LLM["🟧 LLM  ⏱ llm.generate<br/>FDD → Sonnet 4.6 structured (DIAGNOSIS_SCHEMA)<br/>other → Haiku 4.5 prose"]
        LLM --> GUARD["hallucination guard  ⏱ guard<br/>(every number vs grounded_values)"]
        GUARD -->|ungrounded found| RETRY["strict regenerate once → re-check"]
        GUARD -->|clean| OUT
        RETRY --> OUT["answer + grounding_ok"]
    end

    OUT --> CHART["🟦 build_chart()  ⏱ chart.build<br/>(only if wants_chart; readings_in_window + LTTB)"]
    DEC --> RESP["ChatResponse<br/>(answer, citations, chart, timings, elapsed_ms)"]
    CHART --> RESP
```

The single **`llm.generate`** span dominates wall-clock (~85–90%); everything in
`retrieve` (routing, RDS, Qdrant, correlator) is a few seconds combined. Total
latency is therefore provider-bound and reported as an *observed* metric, not
gated.

---

## 2. General BMS paths (RDS-only, Haiku narration)

### 2.1 `point_value` — value at an instant, or a windowed trend / chart
```mermaid
flowchart LR
    A["point_value(d)"] --> B["resolve_topic(equipment, metric)  🟦 rds.topics_for_equipment"]
    B -->|no topic| DEC["decline"]
    B --> C{"exact_ts?"}
    C -->|yes| D["🟦 rds.point_value_at → single value<br/>ground value → CONCLUSIVE"]
    C -->|"window / chart"| E["🟦 rds.window_summaries → min/max/mean/std/last<br/>ground all stats + range → CONCLUSIVE"]
    D & E --> R["RetrievalResult"]
```
A chart request is a windowed `point_value` with `wants_chart=True`; the chart
itself is built later by `build_chart` (§5), not in the path.

### 2.2 `stats` — aggregation over a window
```mermaid
flowchart LR
    A["stats(d)"] --> B["resolve_topic  🟦 rds.topics_for_equipment"]
    B --> C["🟦 rds.window_summaries"]
    C -->|no data| DEC["decline"]
    C --> D["pick agg (avg/min/max) + ground full stats → CONCLUSIVE"]
```

### 2.3 `setpoint_compliance` — three sub-modes
```mermaid
flowchart TD
    A["setpoint_compliance(d)"] --> M{"mode"}
    M -->|"child-zone ranking<br/>('which VAV worst…')"| Z["🟦 rds.child_zone_cooling_compliance_rank<br/>(pivots child VAVs via systemRef)"]
    M -->|"explicit threshold<br/>('above 75°F')"| T["🟦 rds.count_threshold → n_match / n_total (%)"]
    M -->|"bare comparison"| S["🟦 rds.window_summaries (sensor)<br/>+ 🟦 rds.window_summaries (setpoint sibling) → SUGGESTIVE"]
    Z & T & S --> R["RetrievalResult"]
```

---

## 3. Fault paths

### 3.1 `fault_lookup` — count / duration (RDS-only)
```mermaid
flowchart LR
    A["fault_lookup(d)"] --> B["_matching_events(d)<br/>🟦 rds.fault_events_overlapping (windowed)<br/>or 🟦 rds.fault_events_for<br/>+ filter by fault_phrase tokens"]
    B --> C["ground fault_count, each event dur, total → CONCLUSIVE"]
```

### 3.2 `fdd_fault_explain` — the primary use case (RDS + Qdrant + Sonnet)
```mermaid
flowchart TD
    A["fdd_fault_explain(d)"] --> SEL["_select_fault_equipment(d)<br/>probe each named unit (strict phrase match)<br/>🟦 rds.fault_events_overlapping / _for"]
    SEL -->|no events| FB["semantic fallback 🟪 qdrant.search<br/>(guidance) → INSUFFICIENT"]
    SEL --> DOCS["fault_context_by_id(fault_id)<br/>🟪 qdrant.search (embed + ANN)"]
    DOCS --> CORR["first_deviation_order  ⏱ correlator<br/>🟦 rds.topics_for_equipment<br/>🟦 rds.readings_in_window (2h baseline + fault window)<br/>→ which point deviated FIRST (z-score)"]
    CORR --> XE{"2nd equipment<br/>mentioned?"}
    XE -->|yes| XEC["_add_cross_equipment_context<br/>🟦 rds.window_summaries × upstream points × events<br/>(sustained mean vs setpoint) → SUGGESTIVE"]
    XE -->|no| SUFF
    XEC --> SUFF["_fdd_sufficiency<br/>(DECLINE if asked quantity absent;<br/>SUGGESTIVE if cross-equip / no docs; else CONCLUSIVE)"]
    SUFF --> R["RetrievalResult<br/>(events, correlation, cross_equipment, grounded_values)"]
```
Then generation (§4) fetches supplementary window stats
(🟦 `rds.topics_for_equipment` + 🟦 `rds.window_summaries` on the fault-context
`related_point_ids`) and calls Sonnet with the structured 5-step schema.

A why / FDD answer does **not** attach a chart on the first turn. The API
appends a graph offer; if the next message is a short yes, it re-retrieves the
prior why question with `wants_chart=True` and plots every topic on that unit
over the diagnostic window (±12h around the named instant). A short no skips the plot. If the original why
already contained a plot/chart cue, the chart is shown immediately and the
offer is skipped.

### 3.3 Cross-equipment special case (e.g. "did AHU_1-0 supply cause the VAV_1-1 fault?")
```mermaid
flowchart LR
    Q["names TWO units<br/>(upstream AHU + downstream VAV)"] --> S["_select_fault_equipment:<br/>fault is on whichever unit phrase-matches<br/>(VAV_1-1), NOT the first mention"]
    S --> RP["repoint pipeline at fault unit<br/>(grounding, correlator, sufficiency)"]
    RP --> U["_add_cross_equipment_context:<br/>ground UPSTREAM unit's sustained mean<br/>(SAT, pressure, CHW valve) per event"]
    U --> J["prompt: judge upstream on mean-vs-setpoint,<br/>hedge, inspect both → SUGGESTIVE"]
```

---

## 4. `equipment_info` + the generation / guard detail

### 4.1 `equipment_info` (Qdrant-only, Haiku prose)
```mermaid
flowchart LR
    A["equipment_info(d)"] --> B["🟪 qdrant.search<br/>(doc_types = equipment, point; filter by equipment_id)"]
    B -->|"top score < 0.45"| DEC["decline"]
    B --> C["CONCLUSIVE → describe equipment/points"]
```

### 4.2 Generation + hallucination guard (all non-decline answers)
```mermaid
flowchart TD
    G["generate(result)  ⏱ generate"] --> FDD{"intent == FDD?"}
    FDD -->|yes| SUP["_prepare_fdd_grounding<br/>🟦 rds.topics_for_equipment + 🟦 rds.window_summaries<br/>(ground related-point window stats)"]
    FDD -->|no| BLD
    SUP --> BLD["build prompt"]
    BLD --> CALL["🟧 llm.generate  ⏱ llm.generate<br/>FDD: Sonnet structured (concise 1280 tok)<br/>other: Haiku prose (1024 tok)"]
    CALL --> GUARD["guard.ungrounded_numbers  ⏱ guard<br/>skip dates / event-ids / equipment-ids;<br/>declines make no claim"]
    GUARD -->|clean| DONE["grounding_ok = true"]
    GUARD -->|ungrounded| STR["strict regenerate (no-delta rule)  ⏱ llm.generate<br/>→ re-check  ⏱ guard"]
    STR --> DONE2["grounding_ok = pass/fail flag"]
```

---

## 5. Streaming path (`/chat/stream`, `GENERATION_STREAMING=true`)

```mermaid
sequenceDiagram
    participant UI as Frontend
    participant API as /chat/stream
    participant R as retrieve()
    participant G as generate_stream()
    participant LLM as 🟧 Sonnet/Haiku
    participant CH as 🟦 build_chart

    UI->>API: POST question
    API->>R: retrieve()  ⏱ retrieve (route, RDS, Qdrant, correlator)
    R-->>API: RetrievalResult
    API->>G: generate_stream(result)
    Note over G,LLM: FDD → structured tool-call, rendered section-by-section<br/>other → prose token stream
    LLM-->>G: input_json / text deltas  ⏱ llm.generate
    G-->>API: ("delta", text) per completed section/token
    API-->>UI: SSE data:{token}  (first paint ~11–15s FDD, ~2s caption)
    G->>G: guard on completion
    alt ungrounded first pass (rare)
        G->>LLM: authoritative generate() (structured + strict)
        G-->>API: ("replace", full answer)
        API-->>UI: SSE data:{replace}  (UI resets bubble)
    end
    G-->>API: ("final", GenerationResult)
    API->>CH: build_chart()  ⏱ chart.build  (AFTER stream, if wants_chart)
    CH-->>API: chart payload
    API-->>UI: SSE data:{...done, chart, timings}
```

Key ordering choices: the chart is built **after** the answer streams (so a wide
chart's raw-readings fetch never delays first token), and the final text is always
**guard-verified** (a rare ungrounded first pass is replaced, not shown as final).

---

## 6. Where latency is measured — span definitions

Every labelled step above records an `building_diagnostics.obs` span. Per run, `structured_eval`
aggregates them into `evaluation_runs.latency_breakdown` (median / p90 / mean / total /
count per label); the live API returns the raw per-request spans in
`ChatResponse.timings`; and the per-question JSONL stores each request's `timings`.

### Two kinds of span — buckets vs leaves (READ THIS)

Spans **nest**. Some are *roll-up buckets* that contain other spans; others are *leaf*
measurements of a single call. This is deliberate — it lets you read latency at any
depth — but it means **you sum *within* a label, never *across* nested labels** (adding
`generate` + `llm.generate` double-counts).

| Span | Kind | Scope — what it measures |
|---|---|---|
| `retrieve` | bucket | the whole `retrieve()`: routing + rewrite + the path's DB/Qdrant work |
| `route` / `route.rewritten` | leaf | one `Router.route()` (rules-only, ~1 ms) |
| `rewrite` | leaf | the Gemini rewrite LLM call (only when router confidence is low) |
| `path.<intent>` | bucket | one retrieval path (e.g. `path.fdd_fault_explain`) end-to-end |
| `rds.<fn>` | leaf | **one** RDS query, named by its `queries.py` function (e.g. `rds.readings_in_window`) |
| `embed` | leaf | one embedding encode (local MiniLM) |
| `qdrant.search` | leaf | one Qdrant ANN query |
| `correlator` | bucket | `first_deviation_order` — contains its `rds.topics_for_equipment` + `rds.readings_in_window` |
| `chart.build` | bucket | `build_chart` — contains its `rds.readings_in_window` + LTTB downsampling |
| `generate` | bucket | the whole `generate()`: FDD grounding queries + prompt build + LLM call(s) + guard |
| `llm.generate` | leaf | **one** model API call (meta: `model`, `mode` = prose / structured / *-stream) |
| `guard` | leaf | one hallucination-guard pass over the answer |

**`generate` vs `llm.generate` are not duplicates.** `generate` ⊇ `llm.generate`:
`generate` is the whole generation phase (supplementary grounding + prompt + the model
call + the guard + any retry), while `llm.generate` is *only* the model network call.
The gap between them is the non-LLM generation work (grounding RDS reads + guard).

**Counts can exceed the question count, on purpose.** `llm.generate` fires **once per
model call**, so a strict-retry (guard rejected the first pass) adds a second
`llm.generate` inside the same `generate` — e.g. a 46-question run showed 46 `generate`
buckets but 51 `llm.generate` calls (5 retries). Likewise `rds.topics_for_equipment`
fires many times per question (resolve-topic + correlator + generation grounding), so its
`count` is well above 46. (This is also why aggregate `llm.generate` median can read
*slightly higher* than `generate` median even though per-question `generate ≥ llm.generate`
always holds — the two aggregates are over different-sized samples, and the extra
`llm.generate` samples are slow FDD retries.)

Typical FDD shares:

| Span | Datastore / model | Typical |
|---|---|---|
| `route` | in-process rules | ~1 ms |
| `rds.fault_events_*` | 🟦 RDS | 0.1–0.5 s |
| `embed` + `qdrant.search` | local model + 🟪 Qdrant | 0.1–0.5 s |
| `correlator` (topics + `readings_in_window`) | 🟦 RDS (1.6B-row `data`) | 1–4 s |
| `rds.window_summaries` | 🟦 RDS | 0.5–2 s |
| **`llm.generate`** | 🟧 Sonnet 4.6 | **~16–20 s** |
| `guard` | in-process regex | ~1 ms |
| `chart.build` (`readings_in_window` + LTTB) | 🟦 RDS | ~10–14 s (wide window) |

## Pointers
- Router / paths / correlator: `backend/building_diagnostics/retrieval/`. Generation + guard: `backend/building_diagnostics/generation/`.
- Streaming design: [`28-wk8-streaming.md`](28-wk8-streaming.md). Latency: [`26-wk8-latency.md`](26-wk8-latency.md).
- Telemetry: `backend/building_diagnostics/obs.py`. KPI logging: `backend/building_diagnostics/feedback/store.py` (`evaluation_runs`).
