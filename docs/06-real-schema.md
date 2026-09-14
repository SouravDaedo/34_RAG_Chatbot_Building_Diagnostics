# Building Diagnostics Assistant — REAL Database Schema (verified)

> Captured from the sample RDS database via the bastion tunnel. The common logical
> tables (`equipment`, `points`, `timeseries`, `zones`, `fault_logs`, and
> `equipment_relationships`) do not exist as named. The database is a
> **VOLTTRON BAS historian + Haystack tagging +
> a custom FDD/fault layer**. Server: PostgreSQL 16.11 (Aurora). DB: `bas_data`.

## Logical → real mapping
| Logical concept | Real table(s) | Notes |
|---|---|---|
| `equipment` | `equipment_details` | equipment_id, name, floor, zone, space, property_id, **parent_equipment**, parent_type |
| `equipment_relationships` | `equipment_details.parent_equipment` (+ `equipment_tag`/`tag`) | VAV→AHU encoded by parent_equipment; Haystack refs (airRef…) via tags |
| `points` | `topics` | topic_id, topic_name, equipment_id, unit, kind, **dis** (display name) |
| `timeseries` | **`data`** | ts, topic_id, **value_string (TEXT)** — ⚠ **~1.6 BILLION rows** |
| `zones` | columns on `equipment_details` (zone/space/floor) | no separate zones table |
| `fault_logs` | **`fault_event`** (+ `fault_topic`) | logged fault occurrences (~15 for our building); `fault_logs` table removed |
| FDD rule set / troubleshooting | `fault_information` (+ `fault_topic`, `fault_parameter`, `fault_detection_config`, `parameter`) | **root_causes stored in-DB** (see below) |
| Haystack tags | `tag` + `topic_tag` + `equipment_tag` | ~527 tag names incl. ahu, airRef, airTerminalUnit… |

## ⚠ Critical: the `data` historian (~1.6 billion rows)
- Columns: `ts timestamptz`, `topic_id int`, `value_string text`.
- **Never scan unfiltered.** Always `WHERE topic_id IN (...) AND ts BETWEEN ... AND ...`.
- `value_string` is **TEXT** — cast for maths: `value_string::numeric` (guard against non-numeric / nulls).
- Daily-summary chunks are not ingested. Fault-window stats come from query-time SQL (`window_summaries`) over FDD-relevant topics and bounded windows. Never scan `data` unfiltered. (Verify an index on `data(topic_id, ts)` exists — almost certainly the VOLTTRON PK.)
- `aggregate_topics` (agg_topic_id, agg_topic_name, agg_type, agg_time_period) hints at a VOLTTRON aggregate historian — **check if it's populated**; if so, pre-aggregated rollups could replace expensive `data` scans.

## topics — the point catalogue (~61.8k rows)
- `topic_name` format: `{property_uuid}/{equipment_name}/{point_name}`
  e.g. `f22f…/AHU_1-0/AHU_1-0_Disc_airtemp`
- `dis` = short display name e.g. `AHU_1-0_Disc_airtemp`; `kind` = `float` etc.; `unit` = Haystack unit.
- **Point-name → HVAC measurement decoding** (observed on AHU_1-0):
  | Suffix | Measurement | Brief term |
  |---|---|---|
  | `_Disc_airtemp` | discharge/supply air temp | **SAT** |
  | `_Disc_airtemp-sp` | discharge air temp setpoint | SAT setpoint |
  | `_OA_airtemp` | outside air temp | OAT |
  | `_Ret_airtemp` | return air temp | RAT |
  | `_Mix_airtemp` | mixed air temp | MAT |
  | `_ChwValve_cmd` | chilled water valve cmd | cooling coil cmd |
  | `_HwValve_cmd` | hot water valve cmd | heating coil cmd |
  | `_OA_damper-cmd` | outside air damper cmd | OA damper |
- Units present (**current, post June-2026 repopulation**): `degreesFahrenheit` (17),
  `percent` (14), `cubicFeetPerMinute` (13), `noUnits` (8), `kilowatt` (6),
  `partsPerMillion` (3), `inchesOfWater` (2).
  - ⚠ **Unit system changed in the June 2026 repopulation.** Our building (`f22f113d`)
    was re-expressed from **SI → US customary** units: `degreesCelsius → degreesFahrenheit`,
    `litersPerSecond → cubicFeetPerMinute`, `pascals → inchesOfWater`, and **6 new
    `kilowatt` power points were added** (this is the topic count growing 57 → 63).
    Both the values *and* the `unit` labels changed together, so the data is internally
    consistent (e.g. `Disc_airtemp` ~48–85 °F, `degreesFahrenheit`). The original 2026-06-01
    capture below (and the `docs/07` trace) reflect the **old Celsius** snapshot — kept for
    history. This resolves the earlier "°F under a Celsius label" caveat: it is now genuinely
    Fahrenheit, correctly labelled.

## equipment_details (small — ~4–10 rows)
Sample: `104 AHU_1-0` (parent NULL), `105 VAV_1-1`, `106 VAV_1-2`, `107 VAV_1-3` (all parent_equipment=104). So the equipment hierarchy (VAV→AHU) is `parent_equipment`. The sample database contains one property (property_id `f22f113d-…`).

## Fault model
- **`fault_event`** (~15 for our building) — actual occurrences: `event_id`, `equipment_id`, `fault_id`, `property_id` (uuid), `start_time`, `end_time`, `logged_at`, `topic_readings` (jsonb). The old `fault_logs` table was removed (2026-06 sponsor migration). Ingestion aliases `event_id AS log_id` so downstream chunk code is unchanged.
- **`fault_topic`** — links `fault_id` → `topic_id`; join to `topics` on the same `equipment_id` to resolve the faulting point (12/15 events linked as of June 2026). For unlinked events, ingestion currently leaves the faulting point unset unless we add a way to derive a point hint from `fault_event` (e.g. decoding `topic_readings`).
- **`fault_information`** (~84) — fault definitions: fault_id, short/long name, fault_description, **`root_causes`** (semicolon-separated text!), function_name, class_name. Example: `ahu_0001 = "SAT Hunting Detected"`, root_causes = "Improper PI control tuning…; Faulty or lagging SAT sensor…". **This is effectively the FDD rule set + troubleshooting guidance, in-DB** — partially contradicts the brief's "root causes are never in the DB". Use it as candidate-cause grounding for the LLM (still apply calibration per `docs/03`).
- `fault_parameter`/`parameter` (thresholds), `fault_detection_config` (per-equipment config, intervals).
- fault_id naming: `ahu_0001`, `ahu_0002`, … (per fault type).

## Other tables
`property` (buildings, 1 row), `meta` / `aggregate_topics` (VOLTTRON), an access-control table, and `cron.*` (pg_cron jobs).

## Open questions / W1 follow-ups
1. ~~**equipment_id mismatch:**~~ **RESOLVED** — older `fault_logs` mixed two properties.
   `966997` belongs to property `7264377a` (NOT in the `property` table, Fahrenheit
   data); our building is `f22f113d` with equipment 104–107. Scope to `f22f113d`.
   Decide with supervisor whether `7264377a` is in scope at all.
2. ~~Index on `data`~~ **RESOLVED** — PK is `data(ts, topic_id)` (ts-leading, so
   time-bounded queries are efficient; full-topic-history scans are not).
   `aggregate_topics` and `daily_data` are **empty for our property** → aggregate
   from `data` directly.
3. ~~Temperature unit semantics~~ **RESOLVED, then CHANGED.** On the original
   2026-06-01 snapshot `f22f113d` was Celsius (SAT ~9–17 °C). The **June 2026
   repopulation converted it to US customary units** — temps are now
   `degreesFahrenheit` (SAT ~48–85 °F), airflow `cubicFeetPerMinute`, pressure
   `inchesOfWater` (see the units note above). All current code, eval ground truths,
   and re-ingested fault docs must use the **Fahrenheit/Imperial** values. The current
   example evaluation set already does.
4. ~~How faults link to topics~~ **RESOLVED** — primary (and currently only) path is
   `fault_event` → `fault_topic` → `topics` (same `equipment_id`), resolving **12/15**
   events. The `faults.py::resolve_faulting_topic` tag fallback is wired but **inert**:
   the query exposes `point_name` only via the same `fault_topic` join, so it is NULL
   for exactly the unlinked events that would need the fallback. Those degrade with no
   faulting point until we derive a point hint (e.g. from `topic_readings`).
5. **Open:** map Haystack `airRef`/`spaceRef`/`floorRef` in `tag`/`topic_tag`/
   `equipment_tag` for relationship queries.
6. **Data gap (for supervisor):** as of the June 2026 repopulation all 15 events
   now have a `fault_information` definition (the old ahu_0023/0024 gap is closed),
   but **3 events have no `fault_topic` link** — `ahu_0023`, `ahu_0024`, `atu_0014`
   — so their faulting point can't be resolved. Building Diagnostics Assistant degrades gracefully (the fault
   doc still builds from the windowed timeseries); flag for the supervisor whether
   these should be linked in `fault_topic`.
7. **Watch:** one earlier unexplained empty-read episode on an existing row (see
   `docs/07`) did not reproduce; re-check periodically.

## Impact on our code
`backend/building_diagnostics/db/queries.py` and `ingestion/faults.py` read **`fault_event`** +
**`fault_topic`** (W4, June 2026 sponsor migration). Equipment/point/timeseries
ingestion uses `equipment_details` / `topics` / `data` as documented above.
