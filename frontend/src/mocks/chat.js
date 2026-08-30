/**
 * Mock chat responses — hardcoded from evaluation/dev_questions.json.
 *
 * Each entry mirrors the exact JSON shape the Python FastAPI backend returns:
 *   { answer, intent, sufficiency, citations: string[], grounding_ok, notes, chart? }
 *
 * Citation format (matches backend retrieval engine output):
 *   "event:{event_id}"             — RDS fault_event row
 *   "topic:{topic_id}"             — RDS topics row (BMS point)
 *   "topic:{topic_id}@{ISO ts}"    — RDS topics row at specific timestamp
 *   "fault_context:{fault_id}"     — Qdrant fault_context document
 *   "fault_guidance:{fault_id}"    — Qdrant fault_guidance document
 *   "equipment:{equipment_id}"     — Qdrant equipment document
 *
 * Keyword matching: streamChat() lowercases the question and checks includes(key).
 * Keys are ordered from most-specific to least-specific to avoid early-exit on
 * broad keywords.
 */

import {
  CHART_SAT_HUNTING,
  CHART_CHW_INSUFFICIENT,
  CHART_VAV_AIRFLOW,
  CHART_ECONOMIZER,
  CHART_ZONE_DEVIATION,
  CHART_DAILY_SAT,
  CHART_DISC_AIRTEMP_WEEK,
  CHART_CHW_VALVE_4JULY,
  CHART_ZONE_DAMPER_VAV,
} from './charts.js'

// ── T2-DS-01: SAT Hunting root cause (2 July 2025) ─────────────────────────

const SAT_HUNTING_ANSWER = `## AHU_1-0 SAT Hunting — 2 July 2025

**Root cause:** PI control loop instability on the CHW valve.

5 fault events, 171 min total (42 / 13 / 37 / 23 / 56 min). The CHW valve and SAT oscillate in lock-step — the loop cannot settle at the 56 °F setpoint.

### Root cause ranking
1. **CHW valve PI loop instability (most likely)** — excessive P or I gain causes the valve to over-correct, producing the oscillation pattern visible in the chart.
2. **OA damper disturbance (contributing)** — OA damper leads deviations at 07:24; OA fraction averaging 18.9 % is below the 20 % minimum setpoint, which would excite an already-unstable CHW loop.
3. **Valve oversizing or poor authority (lower likelihood)** — SAT swings ±7 °F despite modest valve command range suggests possible oversizing.

### Recommended checks
1. Pull CHW valve P/I gains; compare against commissioning baseline; run a step-response test.
2. Inspect OA damper actuator and blade linkage; stroke manually 0–100 %.
3. Verify CHW valve actuator is stiction-free across full range.
4. Confirm SAT sensor calibration (topic_id 106543).

**Data gap:** CHW supply water temperature and flow are not in the BMS schema — plant-side inspection required.`

// ── T2-DS-02: SAT deviation 4 July — insufficient CHW cooling ───────────────

const SAT_DEVIATION_ANSWER = `## AHU_1-0 SAT Deviation — 4 July 2025

**Finding:** Insufficient chilled water cooling capacity.

The CHW valve reached **100 % open** by 07:12 UTC and stayed there for the full 420-min fault window (event_id 6). Despite full-open valve, SAT averaged **62.4 °F** against a **56.2 °F setpoint** — a sustained +6 °F deviation.

### First checks (in priority order)
1. **CHW supply water temperature and flow** — most likely cause when valve is fully open yet SAT cannot reach setpoint. Normal CHW supply temp for this application is ~44–46 °F.
2. **Chilled water coil fouling** — biological fouling or scale can reduce coil capacity by 20–40 % without changing valve command.
3. **Air-side obstruction** — blocked coil face or dirty air filter increases leaving air temperature.
4. **OA load on 4 July** — OAT at 12:28 UTC was higher than typical; verify OA fraction was within economizer/ventilation limits.

**SAT setpoint reasonableness:** 56.2 °F at peak summer load is achievable but close to the design limit — confirm the setpoint is appropriate for the current outdoor conditions.`

// ── T2-DS-03: Zone temp fault VAV_1-1 18 July ──────────────────────────────

const ZONE_TEMP_FAULT_ANSWER = `## VAV_1-1 Zone Temperature Out of Range — 18 July 2025

Two fault events:
- **Event 18** (70 min, 07:00–08:10 UTC): zone avg **81.8 °F**, setpoint **75.2 °F** (+6.6 °F deviation)
- **Event 19** (349 min, 08:11–14:00 UTC): zone avg **78.9 °F**, setpoint **75.2 °F** (+3.7 °F deviation)

### Recommended checks (in priority order)
1. **Verify AHU_1-0 supply air temperature** — upstream supply issue is the most common cause of multi-zone overheating. During event 18, AHU_1-0 SAT averaged 63.2 °F against a 56.0 °F setpoint (+7.2 °F), which is consistent with contributing to the zone overheating.
2. **Check VAV_1-1 damper position and airflow delivery** — after the AHU recovered in event 19 (SAT 56.7 °F ≈ setpoint), the zone remained 4.8 °F above setpoint, suggesting a VAV-side factor was also present. Note: a Damper–Airflow Correlation fault was flagged on VAV_1-1 two days later on 20 July.
3. **Check cooling setpoint programming** — confirm the 75.2 °F occupied cooling setpoint is correct for this zone.
4. **Check for zone heat gains** — any internal heat gains (equipment, solar) not accounted for in the cooling design.`

// ── T2-DS-05: Damper–airflow correlation VAV_1-1 20 July ───────────────────

const AIRFLOW_ANSWER = `## VAV_1-1 Damper–Airflow Correlation Fault — 20 July 2025

**Finding:** Damper position (38.6 % open) is inconsistent with the near-zero airflow measured.

At fault start (09:28 UTC), box airflow was **1.0 CFM** against an **848 CFM setpoint** — a near-total delivery failure despite the damper reporting 38.6 % open.

### Root cause ranking
1. **Airflow transducer drift or failure (most likely)** — mean airflow of ~2.7 CFM with max 256 CFM while damper averaged ~39 % is physically inconsistent. Classic signature of a failed differential pressure transducer (Pitot/flow station). Controller continues hunting on a dead sensor signal.
2. **Damper actuator slippage** — BMS-reported position 17–43 % may not reflect actual blade angle if actuator coupling has slipped. Narrow std on position could indicate the actuator is frozen at a false reading.
3. **Physical obstruction** — less likely but possible if duct work was disturbed during maintenance.

### Recommended checks
1. **Inspect airflow transducer** — check Pitot tube for disconnection, condensate blockage, or calibration drift; verify with a handheld flow hood.
2. **Verify damper blade position manually** — stroke damper 0–100 % and compare BMS position feedback against actual blade angle.
3. **Compare with VAV_1-2 and VAV_1-3** — if sister VAVs show similar airflow at similar damper positions, the AHU supply pressure may have dropped.`

// ── T2-DP-05: Economizer not enabled 12 July ────────────────────────────────

const ECON_ANSWER = `## AHU_1-0 Economizer Not Enabled — 12 July 2025

**Finding:** Economizer disabled (Econ_status = 0 throughout the 50-min fault window) despite outdoor conditions favouring free cooling.

- OAT avg **73.2 °F** vs Return Air avg **79.2 °F** — a 6 °F delta normally sufficient to enable free cooling
- CHW valve averaged **59.7 %** — mechanical cooling was in use throughout
- OA damper-cmd averaged only **16.8 %** — near minimum position

### Most likely causes
1. **Economizer control logic disabled or not implemented** — the controller may not have an economizer enable sequence configured, or it was disabled during a previous service call.
2. **OA damper actuator unable to open beyond minimum** — consistent with OA_damper-cmd=16.8 % but OA_damper-pos may be lower (link to Invalid OA Damper Position fault on 14 July).
3. **OAT high-limit lockout set too conservatively** — if the economizer enable threshold is set below actual OAT (e.g. 65 °F), the economizer will never enable in summer.

### Recommended checks
1. Review the AHU control sequence for the economizer enable/disable logic.
2. Compare OA_damper-cmd vs OA_damper-pos during the fault window.
3. Confirm the OAT high-limit lockout setpoint in the BAS.

**Note:** Physical inspection of the economizer control module and OA damper actuator is required — BMS data confirms the symptom but cannot identify which cause is active.`

// ── T2-DP-01: Invalid OA damper → No fresh air (14–16 July) ────────────────

const OA_DAMPER_ANSWER = `## AHU_1-0 OA Damper Chain Fault — 14 and 16 July 2025

**Finding:** Likely related — the Invalid OA Damper Position fault on 14 July explains the 7 No Fresh Air While Occupied faults on 16 July.

**Evidence from 14 July (event_id 10, 419 min):**
- OA_damper-cmd averaged **19.9 %** (commanded open)
- OA_damper-pos averaged only **0.6 %** (physically near-closed)
- A 19.3 % gap between command and position confirms the damper was stuck near-closed despite being commanded open.

**16 July pattern (events 11–17, 7 events, 5–56 min each):**
A stuck-closed OA damper would severely restrict outside air delivery, consistent with repeated No Fresh Air While Occupied detections during the occupied period.

**Caveat:** The BMS data cannot confirm whether the damper remained stuck on 16 July (no Invalid OA Damper Position fault was raised that day). Physical inspection of the OA actuator between 14–16 July is required to confirm continuity of the fault.

### Recommended checks
1. Inspect OA damper actuator for mechanical binding or slipping coupling.
2. Stroke the damper manually 0–100 % and compare BMS position feedback.
3. Check the actuator feedback signal wiring for disconnection.`

// ── T1-PV-01: Point value — discharge air temp 09:58 UTC 2 July ─────────────

const DISC_AIRTEMP_ANSWER = `The discharge air temperature on AHU_1-0 at **09:58 UTC on 2 July 2025** was **62.6 °F**.

This reading falls in the inter-fault period between event_id 2 (ended 09:42 UTC) and event_id 3 (started 10:00 UTC), so the SAT is temporarily back near its elevated mean before the next hunting cycle begins. The 56 °F setpoint was not being met at this timestamp.`

// ── T1-PV-05: Zone temp VAV_1-1 09:36 UTC 18 July ──────────────────────────

const VAV_ZONE_TEMP_ANSWER = `The zone temperature in VAV_1-1 at **09:36 UTC on 18 July 2025** was **79.3 °F**.

This reading falls during event_id 19 (Zone Temperature Out of Range, 08:11–14:00 UTC). The occupied cooling setpoint at that time was 75.2 °F — the zone was **4.1 °F above setpoint**.`

// ── T1-ST-01/02: Stats — discharge air temp week of 1–7 July ────────────────

const SAT_STATS_ANSWER = `**AHU_1-0 Discharge Air Temperature — 1 to 7 July 2025**

| Statistic | Value |
|-----------|-------|
| Average   | **69.9 °F** |
| Minimum   | **48.0 °F** |
| Maximum   | ~72.4 °F |

The minimum of 48.0 °F occurred during the SAT hunting oscillation on 2 July, when the CHW valve over-corrected and momentarily drove the supply temperature 8 °F below setpoint. The elevated average (69.9 °F vs the 56 °F setpoint) reflects the sustained SAT deviation on 4 July (event_id 6, 420 min).`

// ── T1-FC-01/02: Fault counts — SAT hunting 2 July ──────────────────────────

const SAT_FAULT_COUNT_ANSWER = `**AHU_1-0 SAT Hunting — 2 July 2025**

| | |
|---|---|
| **Event count** | **5 events** |
| **Total duration** | **171 minutes** |
| Individual durations | 42, 13, 37, 23, 56 min |

The pattern of repeated short-cycle events — with inter-fault gaps of 8–22 min — is characteristic of PI loop instability: the loop temporarily settles near setpoint, then overshoots again. Event_ids: 1–5.`

// ── T1-FC-03: Total fault count AHU_1-0 July ────────────────────────────────

const AHU_FAULT_COUNT_ANSWER = `**AHU_1-0 — Total fault events in July 2025: 17**

| Date | Fault | Count |
|------|-------|-------|
| 2 Jul | ahu_sat_hunting | 5 |
| 4 Jul | ahu_sat_deviation_from_setpoint | 1 |
| 6 Jul | ahu_unexpected_ht_valve_open | 1 |
| 10 Jul | ahu_cycling_when_unoccupied | 1 |
| 12 Jul | ahu_economizer_not_enabled | 1 |
| 14 Jul | ahu_invalid_oa_damper_position | 1 |
| 16 Jul | ahu_no_fresh_air_while_occupied | 7 |`

// ── T1-IDK: Equipment doesn't exist ─────────────────────────────────────────

const IDK_AHU2_ANSWER = `**AHU_2-0 does not exist in this dataset.**

The equipment monitored in this BMS instance is:
- **AHU_1-0** (Floor 1 air handling unit, equipment_id = 104)
- **VAV_1-1**, **VAV_1-2**, **VAV_1-3** (Floor 1 terminal units, equipment_ids 105–107)
- **CHW-PLANT_1** (equipment_id = 200) and **HW-PLANT_1** (equipment_id = 199) — central plant, no floor assignment

No fault events exist for AHU_2-0 because it is not part of this dataset.`

const IDK_FLOOR2_ANSWER = `**No equipment on Floor 2 is available in this dataset.**

All monitored equipment is on **Floor 1** (floorRef = '1'): AHU_1-0, VAV_1-1, VAV_1-2, VAV_1-3. The central plant units (CHW-PLANT_1, HW-PLANT_1) have no floor assignment. There is no equipment with floorRef = '2'.`

// ── T1-CC-01/02/03: Chart requests ──────────────────────────────────────────

const DISC_AIRTEMP_CHART_ANSWER = `Here is the discharge air temperature for AHU_1-0 from 1 to 7 July 2025.

The chart shows the SAT oscillating across five hunting events on 2 July (fault windows shaded red), then a sustained +6 °F elevation on 4 July when the CHW valve was fully open. The dashed reference line marks the 56 °F setpoint.`

const CHW_VALVE_CHART_ANSWER = `Here is the chilled water valve command on AHU_1-0 for 4 July 2025.

The valve climbed to 100 % by mid-morning and remained there for the full 420-minute fault window (SAT deviation fault, event_id 6). SAT averaged 62.4 °F against a 56.2 °F setpoint — a +6 °F sustained deviation despite the valve being fully open.`

const VAV_ZONE_DAMPER_CHART_ANSWER = `Here is the zone temperature and damper position for VAV_1-1 from 18 to 20 July 2025.

The chart covers two fault events: the Zone Temperature Out of Range events on 18 July (zone peaking at ~82 °F, cooling setpoint 75.2 °F) and the Damper–Airflow Correlation fault on 20 July (damper at ~39 % but near-zero airflow delivery).`

// ── MOCK_RESPONSES (ordered: most specific first) ───────────────────────────

export const MOCK_RESPONSES = {

  // Point values
  '09:58 utc on 2 july': {
    answer: DISC_AIRTEMP_ANSWER,
    intent: 'point_value',
    sufficiency: 'conclusive',
    citations: ['topic:106543@2025-07-02T09:58', 'event:2'],
    grounding_ok: true,
    notes: [],
    chart: null,
  },

  '09:36 utc on 18 july': {
    answer: VAV_ZONE_TEMP_ANSWER,
    intent: 'point_value',
    sufficiency: 'conclusive',
    citations: ['topic:106558@2025-07-18T09:36', 'event:19'],
    grounding_ok: true,
    notes: [],
    chart: null,
  },

  // Stats
  'average discharge air temperature': {
    answer: SAT_STATS_ANSWER,
    intent: 'stats',
    sufficiency: 'conclusive',
    citations: ['topic:106543', 'event:5', 'event:6'],
    grounding_ok: true,
    notes: [],
    chart: null,
  },

  'minimum discharge': {
    answer: SAT_STATS_ANSWER,
    intent: 'stats',
    sufficiency: 'conclusive',
    citations: ['topic:106543'],
    grounding_ok: true,
    notes: [],
    chart: null,
  },

  // Fault counts
  'how many sat hunting': {
    answer: SAT_FAULT_COUNT_ANSWER,
    intent: 'fault_count',
    sufficiency: 'conclusive',
    citations: ['event:1', 'event:2', 'event:3', 'event:4', 'event:5'],
    grounding_ok: true,
    notes: [],
    chart: null,
  },

  'total duration of sat hunting': {
    answer: SAT_FAULT_COUNT_ANSWER,
    intent: 'fault_count',
    sufficiency: 'conclusive',
    citations: ['event:1', 'event:2', 'event:3', 'event:4', 'event:5'],
    grounding_ok: true,
    notes: [],
    chart: null,
  },

  'how many fault events': {
    answer: AHU_FAULT_COUNT_ANSWER,
    intent: 'fault_count',
    sufficiency: 'conclusive',
    citations: ['event:1', 'event:6', 'event:7', 'event:8', 'event:9', 'event:10'],
    grounding_ok: true,
    notes: [],
    chart: null,
  },

  // Chart requests
  'plot the discharge air temperature': {
    answer: DISC_AIRTEMP_CHART_ANSWER,
    intent: 'trend',
    sufficiency: 'conclusive',
    citations: ['topic:106543', 'event:2', 'event:6'],
    grounding_ok: true,
    notes: [],
    chart: CHART_DISC_AIRTEMP_WEEK,
  },

  'show me the chilled water valve': {
    answer: CHW_VALVE_CHART_ANSWER,
    intent: 'trend',
    sufficiency: 'conclusive',
    citations: ['topic:106546', 'topic:106543', 'event:6'],
    grounding_ok: true,
    notes: [],
    chart: CHART_CHW_VALVE_4JULY,
  },

  'chart the zone temperature and damper': {
    answer: VAV_ZONE_DAMPER_CHART_ANSWER,
    intent: 'trend',
    sufficiency: 'conclusive',
    citations: ['topic:106558', 'topic:106566', 'event:18', 'event:19', 'event:20'],
    grounding_ok: true,
    notes: [],
    chart: CHART_ZONE_DAMPER_VAV,
  },

  // Fault diagnosis
  'sat hunting': {
    answer: SAT_HUNTING_ANSWER,
    intent: 'fdd_fault_explain',
    sufficiency: 'conclusive',
    citations: [
      'event:1', 'event:3', 'event:5',
      'topic:106543', 'topic:106546',
      'fault_guidance:ahu_0001',
    ],
    grounding_ok: true,
    notes: [],
    chart: CHART_SAT_HUNTING,
  },

  '4 july': {
    answer: SAT_DEVIATION_ANSWER,
    intent: 'fdd_fault_explain',
    sufficiency: 'conclusive',
    citations: [
      'event:6',
      'topic:106543', 'topic:106546',
      'fault_guidance:ahu_0004',
    ],
    grounding_ok: true,
    notes: [],
    chart: CHART_CHW_INSUFFICIENT,
  },

  'sat deviation': {
    answer: SAT_DEVIATION_ANSWER,
    intent: 'fdd_fault_explain',
    sufficiency: 'conclusive',
    citations: ['event:6', 'topic:106543', 'topic:106546', 'fault_guidance:ahu_0004'],
    grounding_ok: true,
    notes: [],
    chart: CHART_CHW_INSUFFICIENT,
  },

  'zone temperature fault': {
    answer: ZONE_TEMP_FAULT_ANSWER,
    intent: 'fdd_fault_explain',
    sufficiency: 'conclusive',
    citations: [
      'event:18', 'event:19',
      'topic:106558', 'topic:106543',
      'fault_guidance:atu_0006',
    ],
    grounding_ok: true,
    notes: [],
    chart: CHART_ZONE_DEVIATION,
  },

  'airflow': {
    answer: AIRFLOW_ANSWER,
    intent: 'fdd_fault_explain',
    sufficiency: 'conclusive',
    citations: [
      'event:20',
      'topic:106562', 'topic:106566',
      'fault_guidance:atu_0007',
    ],
    grounding_ok: true,
    notes: [],
    chart: CHART_VAV_AIRFLOW,
  },

  'economizer': {
    answer: ECON_ANSWER,
    intent: 'fdd_fault_explain',
    sufficiency: 'suggestive',
    citations: [
      'event:9',
      'topic:106555', 'topic:106540', 'topic:106547',
      'fault_guidance:ahu_0022',
    ],
    grounding_ok: true,
    notes: [],
    chart: CHART_ECONOMIZER,
  },

  'oa damper': {
    answer: OA_DAMPER_ANSWER,
    intent: 'fdd_fault_explain',
    sufficiency: 'suggestive',
    citations: [
      'event:10', 'event:11', 'event:12',
      'topic:106547', 'topic:106548',
      'fault_guidance:ahu_0018',
    ],
    grounding_ok: true,
    notes: ['Root cause unconfirmed — physical inspection of OA actuator required.'],
    chart: null,
  },

  'fresh air': {
    answer: OA_DAMPER_ANSWER,
    intent: 'fdd_fault_explain',
    sufficiency: 'suggestive',
    citations: [
      'event:10',
      'event:11', 'event:12', 'event:13', 'event:14', 'event:15', 'event:16', 'event:17',
    ],
    grounding_ok: true,
    notes: ['Physical inspection of OA actuator required to confirm damper state on 16 July.'],
    chart: null,
  },

  // I-don't-know responses
  'ahu_2-0': {
    answer: IDK_AHU2_ANSWER,
    intent: 'i_dont_know',
    sufficiency: 'insufficient',
    citations: [],
    grounding_ok: true,
    notes: ['Equipment not found — Building Diagnostics Assistant should not fabricate fault events.'],
    chart: null,
  },

  'floor 2': {
    answer: IDK_FLOOR2_ANSWER,
    intent: 'i_dont_know',
    sufficiency: 'insufficient',
    citations: [],
    grounding_ok: true,
    notes: ['No Floor 2 equipment in dataset.'],
    chart: null,
  },

  // Daily trend
  'daily': {
    answer: 'Here is the daily mean supply air temperature for AHU_1-0 over the first week of July 2025. The dashed line shows the 56 °F setpoint. Days 2 and 4 show elevated averages (61.4 °F and 62.3 °F respectively), corresponding to the SAT hunting and insufficient CHW cooling faults.',
    intent: 'stats',
    sufficiency: 'conclusive',
    citations: ['topic:106543', 'event:2', 'event:6'],
    grounding_ok: true,
    notes: [],
    chart: CHART_DAILY_SAT,
  },

  // Fallback for generic "zone temp" (without "fault" keyword)
  'zone temp': {
    answer: 'Zone temperature on VAV_1-1 exceeded the 75.2 °F cooling setpoint during two events on 18 July 2025 (events 18 and 19, total 419 minutes). The deviation chart shows how far above setpoint the zone was during each event.',
    intent: 'fdd_fault_explain',
    sufficiency: 'conclusive',
    citations: ['event:18', 'event:19', 'topic:106558'],
    grounding_ok: true,
    notes: [],
    chart: CHART_ZONE_DEVIATION,
  },

  // Generic plot fallback
  'plot': {
    answer: 'Here is the supply air temperature trend for AHU_1-0 over the fault window on 2 July 2025. The chart shows the SAT oscillating ±7 °F around the 56 °F setpoint across five distinct hunting events (shaded in red).',
    intent: 'trend',
    sufficiency: 'conclusive',
    citations: ['topic:106543', 'topic:106546'],
    grounding_ok: true,
    notes: [],
    chart: CHART_SAT_HUNTING,
  },
}

// ── Citation scores ────────────────────────────────────────────────────────────
// Adds citation_scores to every mock response so the CitationDrawer can read
// scores from the payload (matching the real backend shape) instead of computing
// placeholder hashes in the UI. Qdrant sources get a deterministic placeholder
// float (0.62–0.96); RDS sources (event, topic) get null (direct DB lookup).
const QDRANT_PFXS = new Set(['fault_context', 'fault_guidance', 'equipment', 'point', 'ts_summary'])
function autoScores(citations) {
  const s = {}
  for (const c of citations) {
    const pfx = c.split(':')[0]
    if (QDRANT_PFXS.has(pfx)) {
      let h = 5381
      for (let i = 0; i < c.length; i++) h = ((h << 5) + h + c.charCodeAt(i)) >>> 0
      s[c] = parseFloat((0.62 + (h % 35) / 100).toFixed(2))
    } else {
      s[c] = null
    }
  }
  return s
}
for (const k of Object.keys(MOCK_RESPONSES)) {
  MOCK_RESPONSES[k].citation_scores = autoScores(MOCK_RESPONSES[k].citations)
}

export const DEFAULT_MOCK_RESPONSE = {
  answer:
    'I can help with that. Based on the retrieved data, here is what Building Diagnostics Assistant found:\n\n' +
    '> **Note:** This is a mock response. Connect to the live backend to get real diagnostic answers.\n\n' +
    'The Building Diagnostics Assistant backend processes your question through the retrieval engine (Qdrant + RDS), ' +
    'classifies the intent, fetches relevant fault context and timeseries data, ' +
    'and generates a grounded answer using Claude Sonnet.\n\n' +
    'Try one of these to see a realistic mock response:\n' +
    '- *"What caused the SAT hunting fault on AHU_1-0 on 2 July 2025?"*\n' +
    '- *"Show me the chilled water valve command on AHU_1-0 on 4 July"*\n' +
    '- *"Why was the economizer not enabled on AHU_1-0 on 12 July?"*\n' +
    '- *"Chart the zone temperature and damper position for VAV_1-1 during 18 to 20 July"*\n' +
    '- *"How many SAT hunting fault events occurred on AHU_1-0 on 2 July?"*\n' +
    '- *"What fault events were logged for AHU_2-0?"*',
  intent: 'unknown',
  sufficiency: 'suggestive',
  citations: [],
  grounding_ok: true,
  notes: ['mock response — backend not connected'],
  chart: null,
}
DEFAULT_MOCK_RESPONSE.citation_scores = autoScores(DEFAULT_MOCK_RESPONSE.citations)
