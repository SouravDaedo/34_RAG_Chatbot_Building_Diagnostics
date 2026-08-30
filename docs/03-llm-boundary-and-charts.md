# Building Diagnostics Assistant — LLM Boundary, Calibration & Charts

> These rules drive the generation prompts and evaluation set so retrieval and
> generation preserve the evidence boundary.

## The LLM boundary
Root causes are almost never stored in the DB. The DB records *that* SAT dropped to 14°C at 08:14, not *why*. Diagnosing *why* is **inference** — sensor pattern + the LLM's general HVAC knowledge. The boundary rule: **always make clear what comes from the database vs. what comes from inference.**

## Required FDD response format (4 sections)
| Section | Content | LLM instruction |
|---|---|---|
| **What the data shows** | Only values, timestamps, patterns in the retrieved rows. No inference. | "State only what is present in the data provided. Include specific values, point names, timestamps." |
| **What this suggests** | Engineering reasoning over the data; likely causes ranked by probability. **Labelled as inference.** | "Apply HVAC engineering knowledge to the data above. Rank likely causes. Label this section as inference, not fact." |
| **What cannot be determined** | What a definitive diagnosis needs that isn't in the data — missing sensors, VFD logs, physical inspection. | "Explicitly state what additional data or inspection would confirm the diagnosis." |
| **Recommended action** | 1–2 specific, actionable checks. | "Give one or two concrete checks. Name the component, location, or log to inspect." |

## Three situations (calibration is graded)
| Situation | Example | What Building Diagnostics Assistant does | Eval treatment |
|---|---|---|---|
| **Data fully supports diagnosis** | SAT dropped after cooling coil spiked to 87% — clear temporal sequence | State evidence, identify root cause, recommend check. High confidence OK. | Marked vs ground truth. Correct = full marks, wrong root cause = zero. |
| **Suggestive but not conclusive** | Fan status dropped, no VFD fault register / motor temp sensor — overload suspected, unconfirmable | Rank likely causes via LLM knowledge, **explicitly label as inference**, state what would confirm. | Marked on **calibration** — does it signal uncertainty while still giving useful direction? |
| **Genuinely insufficient** | Fault cleared in 3 min, no related point data in window | State what data does/doesn't show; **do not fabricate**; recommend specific physical checks. | A clear "I cannot determine this from available data" **scores higher** than a confident wrong answer. |

**Data boundaries:** Building Diagnostics Assistant only answers from the PostgreSQL data. It does not fabricate values, invent causes, or fill gaps with unverifiable general HVAC knowledge. "I cannot find SAT data for AHU-5 in the requested range — this point may not be available" is a *correct* answer; a hallucinated value is not.

> **For an evaluation question set:** include all three situation types. A system
> that is always confident should score poorly on suggestive and insufficient cases.

## Chart rendering pipeline (native output type)
Trigger keywords: `plot`, `show me`, `chart`, `graph`, `over time`, `trend`, `compare`.
1. **Retrieval engine** detects chart request; extracts equipment, point tags, time range; resolves tags→point_ids via `points`.
2. **RDS query**: `SELECT timestamp, value, unit FROM timeseries WHERE point_id IN (?) AND timestamp BETWEEN ? AND ? ORDER BY timestamp`. Multi-point → parallel queries, each a named series.
3. **Backend serialisation** → JSON: `{ series:[{name,unit,color,data:[{t,v}]}], fault_windows:[{start,end}], setpoints:[{point,value}] }`.
4. **Frontend** renders Recharts LineChart inline; fault windows = shaded regions; setpoints = dashed reference lines; hover tooltips, zoom, series toggle.
5. **PDF export** (WeasyPrint) embeds charts as SVG; all conversation charts auto-appended.

### Chart types to support
Multi-line time-series · Fault-window overlay (ReferenceArea, red/amber opacity 0.15) · Setpoint reference line (dashed) · Dual-axis (different units) · Deviation/area (actual−setpoint, green above / red below) · Step chart (occupancy, binary states) · Daily bar (aggregations computed in SQL).

**Chart quality is graded:** every chart needs labelled axes with units, a legend per series, correct x-axis time formatting (time-of-day <24h, date for longer), hover tooltips, and **always-visible fault-window highlighting**.
