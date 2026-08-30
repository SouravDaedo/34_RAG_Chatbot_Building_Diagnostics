/**
 * Mock chart payloads — mirrors the shape the Python backend returns alongside answers.
 *
 * Contract (payload the backend serialises from its chart builder):
 *   {
 *     chart_type: 'multiline' | 'deviation' | 'step' | 'daily_bar',
 *     series: [
 *       {
 *         name:     string,          // display label
 *         unit:     string,          // y-axis unit
 *         topic_id: number | null,   // BMS topic_id (null for computed/derived series)
 *         color?:   string,          // optional hex; frontend assigns colour if absent
 *         data:     [{ t: ISO8601, v: number }],
 *       }
 *     ],
 *     fault_windows?: [{ start: ISO8601, end: ISO8601 }],
 *     setpoints?:     [{ name: string, value: number }],
 *   }
 *
 * topic_id values from evaluation/dev_questions.json:
 *   AHU_1-0_Disc_airtemp   106543    AHU_1-0_ChwValve_cmd   106546
 *   AHU_1-0_OA_airtemp     106540    AHU_1-0_Ret_airtemp    106541
 *   AHU_1-0_HwValve_cmd    106545    AHU_1-0_Econ_status    106555
 *   AHU_1-0_OA_damper-cmd  106547    AHU_1-0_OA_damper-pos  106548
 *   AHU_1-0_Disc_air-press 106551    AHU_1-0_SAT_setpt      106544
 *   VAV_1-1_Box_airtemp    106558    VAV_1-1_Box_airflow    106562
 *   VAV_1-1_Damper_pos     106566    VAV_1-1_Gen_occ-coolsp 106559
 */

function genSeries(startISO, points, intervalMin, valueFn) {
  const data = []
  const start = new Date(startISO).getTime()
  for (let i = 0; i < points; i++) {
    const ms = start + i * intervalMin * 60_000
    data.push({ t: new Date(ms).toISOString(), v: Math.round(valueFn(i) * 100) / 100 })
  }
  return data
}

// ── SAT Hunting chart (AHU_1-0 2 July 2025) ────────────────────────────────
const N = 120  // 2-hour window at 1-min intervals
export const CHART_SAT_HUNTING = {
  chart_type: 'multiline',
  series: [
    {
      name: 'Supply Air Temp',
      unit: '°F',
      topic_id: 106543,
      color: '#6366f1',
      data: genSeries('2025-07-02T07:00:00Z', N, 1, (i) =>
        56 + 7 * Math.sin((i / 45) * 2 * Math.PI) + (Math.random() - 0.5) * 1.2,
      ),
    },
    {
      name: 'CHW Valve Cmd',
      unit: '%',
      topic_id: 106546,
      color: '#f59e0b',
      data: genSeries('2025-07-02T07:00:00Z', N, 1, (i) =>
        50 + 8 * Math.sin(((i - 5) / 45) * 2 * Math.PI) + (Math.random() - 0.5),
      ),
    },
  ],
  fault_windows: [
    { start: '2025-07-02T07:05:00Z', end: '2025-07-02T07:47:00Z' },
    { start: '2025-07-02T07:55:00Z', end: '2025-07-02T08:08:00Z' },
  ],
  setpoints: [{ name: 'SAT SP', value: 56 }],
}

// ── CHW valve fully open — insufficient cooling (AHU_1-0 4 July 2025) ───────
export const CHART_CHW_INSUFFICIENT = {
  chart_type: 'multiline',
  series: [
    {
      name: 'Supply Air Temp',
      unit: '°F',
      topic_id: 106543,
      color: '#6366f1',
      data: genSeries('2025-07-04T07:00:00Z', 420, 1, (i) =>
        62.4 + 0.8 * Math.sin((i / 60) * Math.PI) + (Math.random() - 0.5) * 0.5,
      ),
    },
    {
      name: 'CHW Valve Cmd',
      unit: '%',
      topic_id: 106546,
      color: '#ef4444',
      data: genSeries('2025-07-04T07:00:00Z', 420, 1, (i) =>
        Math.min(100, 96 + i * 0.009 + (Math.random() - 0.5) * 1.5),
      ),
    },
  ],
  fault_windows: [{ start: '2025-07-04T07:00:00Z', end: '2025-07-04T14:00:00Z' }],
  setpoints: [{ name: 'SAT SP', value: 56.2 }],
}

// ── VAV airflow vs damper (VAV_1-1 20 July 2025) ────────────────────────────
export const CHART_VAV_AIRFLOW = {
  chart_type: 'multiline',
  series: [
    {
      name: 'Box Airflow',
      unit: 'CFM',
      topic_id: 106562,
      color: '#6366f1',
      data: genSeries('2025-07-20T07:00:00Z', 420, 1, () =>
        Math.max(0, 2.7 + Math.random() * 5),
      ),
    },
    {
      name: 'Damper Position',
      unit: '%',
      topic_id: 106566,
      color: '#10b981',
      data: genSeries('2025-07-20T07:00:00Z', 420, 1, (i) =>
        38 + Math.sin((i / 120) * Math.PI) * 4 + (Math.random() - 0.5) * 2,
      ),
    },
  ],
  fault_windows: [{ start: '2025-07-20T09:28:00Z', end: '2025-07-20T16:28:00Z' }],
  setpoints: [{ name: 'Airflow SP', value: 848 }],
}

// ── Economizer not enabled — OAT vs RAT (AHU_1-0 12 July 2025) ────────────
export const CHART_ECONOMIZER = {
  chart_type: 'multiline',
  series: [
    {
      name: 'Outside Air Temp',
      unit: '°F',
      topic_id: 106540,
      color: '#3b82f6',
      data: genSeries('2025-07-12T07:00:00Z', 50, 1, (i) =>
        73.2 + i * 0.04 + (Math.random() - 0.5) * 0.3,
      ),
    },
    {
      name: 'Return Air Temp',
      unit: '°F',
      topic_id: 106541,
      color: '#f97316',
      data: genSeries('2025-07-12T07:00:00Z', 50, 1, () =>
        79.2 + (Math.random() - 0.5) * 0.4,
      ),
    },
    {
      name: 'CHW Valve Cmd',
      unit: '%',
      topic_id: 106546,
      color: '#8b5cf6',
      data: genSeries('2025-07-12T07:00:00Z', 50, 1, () =>
        59.7 + (Math.random() - 0.5) * 3,
      ),
    },
  ],
  fault_windows: [{ start: '2025-07-12T07:00:00Z', end: '2025-07-12T07:50:00Z' }],
  setpoints: [],
}

// ── Zone temp deviation from setpoint (VAV_1-1 18 July 2025) ─────────────
export const CHART_ZONE_DEVIATION = {
  chart_type: 'deviation',
  series: [
    {
      name: 'Zone Temp',
      unit: '°F',
      topic_id: 106558,
      color: '#6366f1',
      data: genSeries('2025-07-18T07:00:00Z', 420, 1, (i) =>
        80.5 - i * 0.005 + (Math.random() - 0.5) * 0.8,
      ),
    },
    {
      name: 'Cooling Setpoint',
      unit: '°F',
      topic_id: 106559,
      color: '#10b981',
      data: genSeries('2025-07-18T07:00:00Z', 420, 1, () => 75.2),
    },
  ],
  fault_windows: [
    { start: '2025-07-18T07:00:00Z', end: '2025-07-18T08:10:00Z' },
    { start: '2025-07-18T08:11:00Z', end: '2025-07-18T14:00:00Z' },
  ],
  setpoints: [{ name: 'Cooling SP', value: 75.2 }],
}

// ── Daily average SAT bar chart (1–7 July 2025) ────────────────────────────
export const CHART_DAILY_SAT = {
  chart_type: 'daily_bar',
  series: [
    {
      name: 'Mean SAT',
      unit: '°F',
      topic_id: 106543,
      color: '#6366f1',
      data: [
        { t: '2025-07-01T00:00:00Z', v: 57.2 },
        { t: '2025-07-02T00:00:00Z', v: 61.4 },
        { t: '2025-07-03T00:00:00Z', v: 57.8 },
        { t: '2025-07-04T00:00:00Z', v: 62.3 },
        { t: '2025-07-05T00:00:00Z', v: 57.1 },
        { t: '2025-07-06T00:00:00Z', v: 58.4 },
        { t: '2025-07-07T00:00:00Z', v: 56.9 },
      ],
    },
  ],
  fault_windows: [],
  setpoints: [{ name: 'SAT SP', value: 56 }],
}

// ── T1-CC-01: Discharge air temp — 1–7 July 2025 (weekly view) ────────────
export const CHART_DISC_AIRTEMP_WEEK = {
  chart_type: 'multiline',
  series: [
    {
      name: 'Supply Air Temp',
      unit: '°F',
      topic_id: 106543,
      color: '#6366f1',
      data: genSeries('2025-07-01T00:00:00Z', 10080, 1, (i) => {
        const day = Math.floor(i / 1440)
        const base = [57.2, 62.0, 57.8, 62.3, 57.1, 58.4, 56.9][day % 7]
        const noise = Math.sin(i / 120) * 2.5 + (Math.random() - 0.5) * 0.8
        return base + noise
      }),
    },
    {
      name: 'SAT Setpoint',
      unit: '°F',
      topic_id: 106544,
      color: '#94a3b8',
      data: genSeries('2025-07-01T00:00:00Z', 10080, 1, () => 56),
    },
  ],
  fault_windows: [
    { start: '2025-07-02T07:00:00Z', end: '2025-07-02T14:19:00Z' },
    { start: '2025-07-04T07:00:00Z', end: '2025-07-04T14:00:00Z' },
  ],
  setpoints: [{ name: 'SAT SP', value: 56 }],
}

// ── T1-CC-02: CHW valve + SAT on 4 July 2025 ─────────────────────────────
export const CHART_CHW_VALVE_4JULY = CHART_CHW_INSUFFICIENT

// ── T1-CC-03: Zone temp + damper VAV_1-1 18–20 July 2025 ─────────────────
export const CHART_ZONE_DAMPER_VAV = {
  chart_type: 'multiline',
  series: [
    {
      name: 'Zone Temp',
      unit: '°F',
      topic_id: 106558,
      color: '#ef4444',
      data: genSeries('2025-07-18T00:00:00Z', 4320, 1, (i) => {
        const inFault = (i >= 420 && i <= 839) || (i >= 491 && i <= 1259)
        return inFault
          ? 80.5 - (i - 420) * 0.004 + (Math.random() - 0.5) * 0.6
          : 76.0 + Math.sin(i / 180) * 1.2 + (Math.random() - 0.5) * 0.4
      }),
    },
    {
      name: 'Damper Position',
      unit: '%',
      topic_id: 106566,
      color: '#10b981',
      data: genSeries('2025-07-18T00:00:00Z', 4320, 1, (i) => {
        const day2 = i >= 2880
        return day2
          ? 38.6 + Math.sin((i - 2880) / 120) * 4 + (Math.random() - 0.5) * 2
          : 55 + Math.sin(i / 200) * 15 + (Math.random() - 0.5) * 3
      }),
    },
  ],
  fault_windows: [
    { start: '2025-07-18T07:00:00Z', end: '2025-07-18T08:10:00Z' },
    { start: '2025-07-18T08:11:00Z', end: '2025-07-18T14:00:00Z' },
    { start: '2025-07-20T09:28:00Z', end: '2025-07-20T16:28:00Z' },
  ],
  setpoints: [{ name: 'Cooling SP', value: 75.2 }],
}
