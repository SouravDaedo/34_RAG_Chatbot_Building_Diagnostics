/** Ordered colour palette for chart series. */
export const SERIES_COLORS = [
  '#6366f1',  // violet   — primary
  '#f59e0b',  // amber
  '#10b981',  // emerald
  '#ef4444',  // red
  '#3b82f6',  // blue
  '#8b5cf6',  // purple
  '#14b8a6',  // teal
  '#f97316',  // orange
]

/** Pick a stable colour for a series by index. */
export function seriesColor(series, index) {
  return series.color || SERIES_COLORS[index % SERIES_COLORS.length]
}

/**
 * Convert ISO strings in series data to epoch ms (Recharts needs numbers on x-axis).
 * Returns: { ...series, data: [{t: epochMs, v: number}] }
 */
export function normaliseSeriesTime(series) {
  return {
    ...series,
    data: series.data.map((pt) => ({ t: new Date(pt.t).getTime(), v: pt.v })),
  }
}

/**
 * Build the flat tick data array Recharts needs:
 * [{ t: epochMs, <seriesName>: value, ... }]
 */
export function mergeSeriesForRecharts(seriesList) {
  const byTime = new Map()
  for (const s of seriesList) {
    for (const pt of s.data) {
      const key = pt.t
      if (!byTime.has(key)) byTime.set(key, { t: key })
      byTime.get(key)[s.name] = pt.v
    }
  }
  return [...byTime.values()].sort((a, b) => a.t - b.t)
}

/**
 * Determine x-axis tick formatter based on the time span.
 * < 24 h → show time only; ≥ 24 h → show date+time; multi-day → date only.
 */
export function makeXTickFormatter(data) {
  if (!data.length) return (v) => ''
  const span = data[data.length - 1].t - data[0].t
  const h = span / 3_600_000
  if (h < 24)   return (v) => new Date(v).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  if (h < 168)  return (v) => new Date(v).toLocaleDateString('en-GB', { day: '2-digit', month: 'short' }) + ' ' + new Date(v).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  return         (v) => new Date(v).toLocaleDateString('en-GB', { day: '2-digit', month: 'short' })
}

/** Tooltip label formatter (shows the timestamp). */
export function tooltipLabelFormatter(epochMs) {
  const d = new Date(epochMs)
  return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })
    + ' ' + d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' }) + ' UTC'
}

/** Tooltip value formatter: rounds to 2dp + appends unit. */
export function makeTooltipValueFormatter(unitMap) {
  return (value, name) => {
    const unit = unitMap[name] || ''
    const v = typeof value === 'number' ? value.toFixed(2) : value
    return [`${v} ${unit}`.trim(), name]
  }
}

/**
 * Build a unitMap: { seriesName → unit } from the series array.
 * Recharts custom tooltip uses this to show units.
 */
export function buildUnitMap(seriesList) {
  return Object.fromEntries(seriesList.map((s) => [s.name, s.unit || '']))
}

/** Convert fault_windows ISO strings to epoch ms. */
export function normaliseFaultWindows(windows) {
  return (windows || []).map((w) => ({
    start: new Date(w.start).getTime(),
    end:   new Date(w.end).getTime(),
  }))
}

/**
 * Auto-detect chart type from payload when chart_type is not specified.
 * Priority: deviation (has negative delta data) > step > daily_bar > multiline
 */
export function detectChartType(payload) {
  if (!payload) return 'multiline'
  if (payload.chart_type) return payload.chart_type
  if (payload.series?.some((s) => s.step)) return 'step'
  if (payload.series?.length === 1 && payload.series[0].data?.length <= 31) return 'daily_bar'
  return 'multiline'
}

/**
 * Check if series have different units → dual-axis mode.
 */
export function needsDualAxis(seriesList) {
  const units = new Set(seriesList.map((s) => s.unit || ''))
  return units.size > 1
}
