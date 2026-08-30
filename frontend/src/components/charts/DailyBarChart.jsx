/**
 * DailyBarChart — one bar per day for statistical summaries.
 * SQL aggregation is done backend-side; the payload carries daily totals/averages.
 * A dashed ReferenceLine marks the setpoint when present.
 */
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid,
  Tooltip, ReferenceLine, ResponsiveContainer, Legend, Cell,
} from 'recharts'
import { makeTooltipValueFormatter, buildUnitMap, seriesColor } from './chartUtils.js'

const fmtDay = (isoStr) =>
  new Date(isoStr).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })

export default function DailyBarChart({ payload }) {
  if (!payload?.series?.length) return null

  const series = payload.series.map((s, i) => ({ ...s, color: seriesColor(s, i) }))
  const setpoints = payload.setpoints || []
  const unitMap = buildUnitMap(series)
  const valueFormatter = makeTooltipValueFormatter(unitMap)

  // Build flat array for Recharts: [{ day: 'label', <seriesName>: value }]
  const data = series[0].data.map((pt, i) => {
    const row = { day: fmtDay(pt.t) }
    for (const s of series) {
      row[s.name] = s.data[i]?.v ?? null
    }
    return row
  })

  const sp = setpoints[0]?.value
  const unit = series[0]?.unit || ''

  return (
    <ResponsiveContainer width="100%" height={240}>
      <BarChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
        <XAxis dataKey="day" tick={{ fontSize: 11, fill: '#64748b' }} tickLine={false} axisLine={{ stroke: '#cbd5e1' }} />
        <YAxis tick={{ fontSize: 11, fill: '#64748b' }} tickLine={false} axisLine={false}
          label={unit ? { value: unit, angle: -90, position: 'insideLeft', offset: 8, style: { fontSize: 11, fill: '#94a3b8' } } : undefined} />
        <Tooltip
          formatter={valueFormatter}
          contentStyle={{ fontSize: 12, borderRadius: 6, border: '1px solid #e2e8f0' }}
        />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        {sp != null && (
          <ReferenceLine y={sp} stroke="#64748b" strokeDasharray="6 3"
            label={{ value: `SP ${sp}`, position: 'right', fontSize: 10, fill: '#94a3b8' }} />
        )}
        {series.map((s) => (
          <Bar key={s.name} dataKey={s.name} fill={s.color} radius={[3, 3, 0, 0]} maxBarSize={40}>
            {sp != null && data.map((entry, index) => (
              <Cell key={index} fill={entry[s.name] > sp ? '#ef4444' : s.color} />
            ))}
          </Bar>
        ))}
      </BarChart>
    </ResponsiveContainer>
  )
}
