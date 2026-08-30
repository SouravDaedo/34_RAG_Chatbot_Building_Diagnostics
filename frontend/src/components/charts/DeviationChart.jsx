/**
 * DeviationChart — setpoint compliance visualisation.
 * Shows actual value – setpoint as an area: green above zero, red below.
 * Used for "how far above/below setpoint was the zone?" questions.
 *
 * Expects payload.series[0] = actual, payload.series[1] = setpoint (optional).
 * If setpoint series present, computes delta = actual – setpoint.
 * If only one series, treats its values as pre-computed deltas.
 */
import {
  ComposedChart, Area, XAxis, YAxis, CartesianGrid,
  Tooltip, ReferenceLine, ReferenceArea, ResponsiveContainer, Legend,
} from 'recharts'
import {
  normaliseSeriesTime, makeXTickFormatter,
  tooltipLabelFormatter, normaliseFaultWindows,
} from './chartUtils.js'

export default function DeviationChart({ payload }) {
  if (!payload?.series?.length) return null

  const actual  = normaliseSeriesTime(payload.series[0])
  const spSeries = payload.series[1] ? normaliseSeriesTime(payload.series[1]) : null

  // Build delta data
  let data
  if (spSeries) {
    const spMap = new Map(spSeries.data.map((pt) => [pt.t, pt.v]))
    data = actual.data.map((pt) => ({
      t: pt.t,
      delta: pt.v - (spMap.get(pt.t) ?? (payload.setpoints?.[0]?.value ?? 0)),
    }))
  } else {
    data = actual.data.map((pt) => ({ t: pt.t, delta: pt.v }))
  }

  const xFormatter = makeXTickFormatter(data)
  const faultWindows = normaliseFaultWindows(payload.fault_windows)
  const unit = actual.unit || ''

  const CustomTooltip = ({ active, payload: tp, label }) => {
    if (!active || !tp?.length) return null
    return (
      <div className="bg-white border border-slate-200 rounded-lg px-3 py-2 text-xs shadow">
        <p className="text-slate-500 mb-1">{tooltipLabelFormatter(label)}</p>
        <p className={tp[0].value >= 0 ? 'text-red-600' : 'text-blue-600'} >
          {tp[0].value >= 0 ? '▲' : '▼'} {Math.abs(tp[0].value).toFixed(2)} {unit} from setpoint
        </p>
      </div>
    )
  }

  return (
    <ResponsiveContainer width="100%" height={260}>
      <ComposedChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 8 }}>
        <defs>
          <linearGradient id="deviationGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#ef4444" stopOpacity={0.4} />
            <stop offset="50%" stopColor="#ef4444" stopOpacity={0} />
          </linearGradient>
          <linearGradient id="deviationGradNeg" x1="0" y1="1" x2="0" y2="0">
            <stop offset="0%" stopColor="#3b82f6" stopOpacity={0.4} />
            <stop offset="50%" stopColor="#3b82f6" stopOpacity={0} />
          </linearGradient>
        </defs>

        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
        <XAxis dataKey="t" type="number" scale="time" domain={['dataMin', 'dataMax']}
          tickFormatter={xFormatter} tick={{ fontSize: 11, fill: '#64748b' }}
          tickLine={false} axisLine={{ stroke: '#cbd5e1' }} minTickGap={50} />
        <YAxis tick={{ fontSize: 11, fill: '#64748b' }} tickLine={false} axisLine={false}
          label={unit ? { value: `Δ ${unit}`, angle: -90, position: 'insideLeft', offset: 8, style: { fontSize: 11, fill: '#94a3b8' } } : undefined} />

        <Tooltip content={<CustomTooltip />} cursor={{ stroke: '#94a3b8', strokeWidth: 1 }} />
        <Legend wrapperStyle={{ fontSize: 12 }} />

        {faultWindows.map((w, i) => (
          <ReferenceArea key={i} x1={w.start} x2={w.end} fill="#ef4444" fillOpacity={0.07} />
        ))}

        <ReferenceLine y={0} stroke="#64748b" strokeWidth={1.5} />

        <Area
          type="monotone"
          dataKey="delta"
          name={`Δ from setpoint`}
          stroke="#ef4444"
          fill="url(#deviationGrad)"
          strokeWidth={1.5}
          dot={false}
          isAnimationActive={false}
          baseValue={0}
        />
      </ComposedChart>
    </ResponsiveContainer>
  )
}
