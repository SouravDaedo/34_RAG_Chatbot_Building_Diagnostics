# W1 Manual Fault Trace — COMPLETE (+ notes on an earlier read anomaly)

> Updated 2026-06-01 after re-checking. The W1 "trace a fault by hand" benchmark
> is **done**. An earlier conclusion that row reads were broadly "flaky" was
> **mostly a misdiagnosis** — see the correction below.

## ✅ Completed trace (the W1 benchmark output)

**Fault:** `fault_logs.log_id = 1` → `ahu_0001` "SAT Hunting Detected",
equipment 104 (AHU_1-0), faulting point `Supply_Air_Temperature`.
**Window:** 2025-07-02 14:29 → 14:57 (28 min). `last_value = 16.153`.

**Rule (fault_information):** "Supply Air Temperature exhibits oscillatory/hunting
behavior over a 30-minute window, likely due to unstable control."
**Stored root_causes:** Improper PI control tuning (high P or I gain); Faulty or
lagging SAT sensor; Poor valve authority; Incorrect control sequences.

**Evidence — related AHU_1-0 points, fault window ±2h (from `data`):**

> ⚠️ **Units note (added June 2026).** This trace is from the **original 2026-06-01
> Celsius snapshot** and is kept as-is for the historical diagnosis. The **June 2026
> sponsor repopulation converted our building to US customary units** — temperatures
> are now `degreesFahrenheit`, airflow `cubicFeetPerMinute`, pressure `inchesOfWater`
> (see [`06`](06-real-schema.md)). The physics/diagnosis below is unchanged; only the
> scale differs (e.g. SAT 8.9–17.2 °C ≡ 48–63 °F). Current data and the W5 eval set use °F.

| Point (`dis`) | n | min | max | avg | std | unit |
|---|---|---|---|---|---|---|
| ChwValve_cmd | 269 | 32.9 | 61.6 | 50.53 | **5.70** | percent |
| **Disc_airtemp (SAT)** | 269 | 8.9 | 17.2 | 13.45 | **2.58** | °C |
| Disc_airtemp-sp (setpoint) | 269 | 13.1 | 13.4 | 13.27 | 0.07 | °C |
| Mix_airtemp | 269 | 21.5 | 24.3 | 23.06 | 0.51 | °C |
| OA_airtemp | 269 | 16.6 | 24.1 | 21.15 | 2.17 | °C |
| OA_damper-cmd | 269 | 17.9 | 22.6 | 20.36 | 1.05 | percent |
| Ret_airtemp | 269 | 22.9 | 24.1 | 23.52 | 0.27 | °C |

**SAT readings during the window (every 2 min):**
`11.5, 16.1, 16.7, 12.4, 9.0, 11.7, 16.5, 17.2, 12.7, 9.4, 11.5 …`

**Plain-English diagnosis:** SAT swings ±~4 °C (std 2.58) around a perfectly stable
setpoint (std 0.07), and the chilled-water valve command swings in tandem
(32.9–61.6%, std 5.70). That is textbook **control-loop hunting** — the valve is
over-correcting rather than settling. The data fully supports a controls cause
(matches stored root cause "improper PI tuning / poor valve authority"); a sticking
valve or lagging SAT sensor would be the physical things to check. This is a
Situation-1 (data conclusive) case per `docs/03`.

This manual trace is the baseline Building Diagnostics Assistant must reproduce automatically.

## Correction: the "row read issue" was mostly a data gap

What actually happened while building the trace:
- My trace kept selecting `log_id = 14`, which is an **`ahu_0024`** fault.
- **`fault_information` has 81 rows (`ahu_0001`–`ahu_0022`, `atu_*`, `chw_*`,
  `cond_*`, `hw_*`, `vent_*`) but NO `ahu_0024` and NO `ahu_0023`.** They exist in
  `fault_logs` but have no definition row — a **genuine data gap**.
- So `WHERE fault_id='ahu_0024'` correctly returned 0 rows (verified 0/0 unfiltered,
  filtered, and seq-scan; `ahu_0001` returns 1/1 reliably). The resulting
  `IndexError` was misread as connection flakiness.

**Re-test result (2026-06-01):** row reads are **currently stable**.
- 20/20 fresh connections via the cluster endpoint: identical (writer
  `172.31.89.156`, not in recovery, `fault_logs` count 37, `SELECT * WHERE
  log_id=14` = 1 row).
- 40-round stress on the previously-suspect shapes: `SELECT *` on `fault_logs`,
  `topics WHERE equipment_id=104`, and the `data` window query → **0 failures**.
  Only `fault_information WHERE fault_id='ahu_0024'` "failed" (40/40) — the data gap.

## Remaining caveat (watch, not blocking)
Earlier I did observe one genuine anomaly: a session where `SELECT * FROM
fault_logs WHERE log_id=14` returned empty 15/15 while `count(*)` saw the row.
That is real and unexplained, but **does not reproduce now** — likely transient
(e.g. an instance still hydrating during the initial historian load). If it
recurs: capture `inet_server_addr()` on the bad reads and check for a lagging
reader behind the cluster endpoint.

## Data-quality items

> ⚠️ **Mostly superseded by the June 2026 sponsor migration** (see the current
> open questions in [`06`](06-real-schema.md)). In short: `fault_logs` was replaced by
> `fault_event` + `fault_topic`; `ahu_0023`/`0024` now **have** definitions (the gap is
> now 3 events with no `fault_topic` link); `fault_topic` links 12/15 events; and our
> building was converted to **Fahrenheit/Imperial** units. The original items are kept
> below for history.

1. `fault_logs` references `ahu_0023` and `ahu_0024`, which have **no
   `fault_information` definition** — Building Diagnostics Assistant can't explain those faults' rules/root
   causes until added. Handle gracefully (fall back to point evidence only).
2. `fault_logs` mixes two properties: `f22f113d` (the target property, with AHU 104)
   and `7264377a` (equipment 966997) — and `7264377a` is **not in the `property`
   table**. Decide whether `7264377a` is in scope. *(Units note: on the original
   snapshot `f22f113d` was Celsius and `7264377a` Fahrenheit; post-repopulation
   `f22f113d` is now Fahrenheit too.)*
3. `fault_logs.topic_ids` is empty `[]` and `fault_topic` doesn't link our faults —
   related points are resolved via `point_name` → `topics.dis` matching (semantic
   map needed, e.g. `Supply_Air_Temperature` → `*_Disc_airtemp`).
