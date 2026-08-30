/**
 * StepChart — binary / discrete state visualisation.
 * Used for occupancy mode (0/1), fan status, fault active/cleared.
 * Uses type="stepAfter" to render clean state transitions.
 */
import {
  LineChart, Line, XAxis, YAxis, CartesianGrid,
  Tooltip, ReferenceArea, ResponsiveContainer, Legend,
} from 'recharts'
import {
  mergeSeriesForRecharts, normaliseSeriesTime, seriesColor,
  makeXTickFormatter, tooltipLabelFormatter, normaliseFaultWindows,
} from './chartUtils.js'

export default function StepChart({ payload }) {
  if (!payload?.series?.length) return null

  const series = payload.series.map((s, i) => ({ ...normaliseSeriesTime(s), color: seriesColor(s, i) }))
  const data = mergeSeriesForRecharts(series)
  const xFormatter = makeXTickFormatter(data)
  const faultWindows = normaliseFaultWindows(payload.fault_windows)

  return (
    <ResponsiveContainer width="100%" height={200}>
      <LineChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
        <XAxis dataKey="t" type="number" scale="time" domain={['dataMin', 'dataMax']}
          tickFormatter={xFormatter} tick={{ fontSize: 11, fill: '#64748b' }}
          tickLine={false} axisLine={{ stroke: '#cbd5e1' }} minTickGap={60} />
        <YAxis tick={{ fontSize: 11, fill: '#64748b' }} tickLine={false} axisLine={false}
          domain={[-0.1, 1.1]} ticks={[0, 1]}
          tickFormatter={(v) => v === 1 ? 'ON' : v === 0 ? 'OFF' : ''} />
        <Tooltip
          labelFormatter={tooltipLabelFormatter}
          formatter={(v, name) => [v === 1 ? 'ON' : 'OFF', name]}
          contentStyle={{ fontSize: 12, borderRadius: 6, border: '1px solid #e2e8f0' }}
        />
        <Legend wrapperStyle={{ fontSize: 12 }} />
        {faultWindows.map((w, i) => (
          <ReferenceArea key={i} x1={w.start} x2={w.end} fill="#ef4444" fillOpacity={0.08} />
        ))}
        {series.map((s) => (
          <Line key={s.name} type="stepAfter" dataKey={s.name}
            stroke={s.color} strokeWidth={2} dot={false} isAnimationActive={false} />
        ))}
      </LineChart>
    </ResponsiveContainer>
  )
}
