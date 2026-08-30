/**
 * MultiLineChart — the workhorse chart for Building Diagnostics Assistant.
 *
 * Renders all required Recharts features:
 *   - One Line per series, each with a distinct colour
 *   - Fault window shading via ReferenceArea (red, opacity 0.12)
 *   - Setpoint reference lines (dashed, labelled)
 *   - Dual Y-axis when series have different units
 *   - Labelled axes with units, legend, x-axis time formatting
 *   - Tooltip showing exact value + timestamp on hover
 */
import {
  ComposedChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend,
  ReferenceArea, ReferenceLine, ResponsiveContainer,
} from 'recharts'
import {
  mergeSeriesForRecharts, normaliseSeriesTime, seriesColor,
  makeXTickFormatter, tooltipLabelFormatter, makeTooltipValueFormatter,
  buildUnitMap, normaliseFaultWindows, needsDualAxis,
} from './chartUtils.js'

export default function MultiLineChart({ payload }) {
  if (!payload?.series?.length) return null

  const series = payload.series.map((s, i) => ({ ...normaliseSeriesTime(s), color: seriesColor(s, i) }))
  const data = mergeSeriesForRecharts(series)
  const xFormatter = makeXTickFormatter(data)
  const unitMap = buildUnitMap(series)
  const valueFormatter = makeTooltipValueFormatter(unitMap)
  const faultWindows = normaliseFaultWindows(payload.fault_windows)
  const setpoints = payload.setpoints || []
  const dual = needsDualAxis(series)

  // Split series into left-axis (index 0) and right-axis groups when dual
  const leftUnit  = series[0]?.unit || ''
  const rightUnit = dual ? [...new Set(series.map((s) => s.unit))].find((u) => u !== leftUnit) : null

  return (
    <ResponsiveContainer width="100%" height={280}>
      <ComposedChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 8 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />

        <XAxis
          dataKey="t"
          type="number"
          scale="time"
          domain={['dataMin', 'dataMax']}
          tickFormatter={xFormatter}
          tick={{ fontSize: 11, fill: '#64748b' }}
          tickLine={false}
          axisLine={{ stroke: '#cbd5e1' }}
          minTickGap={50}
        />

        {/* Left Y-axis */}
        <YAxis
          yAxisId="left"
          tick={{ fontSize: 11, fill: '#64748b' }}
          tickLine={false}
          axisLine={false}
          label={leftUnit ? { value: leftUnit, angle: -90, position: 'insideLeft', offset: 8, style: { fontSize: 11, fill: '#94a3b8' } } : undefined}
        />

        {/* Right Y-axis (dual-axis mode only) */}
        {dual && rightUnit && (
          <YAxis
            yAxisId="right"
            orientation="right"
            tick={{ fontSize: 11, fill: '#64748b' }}
            tickLine={false}
            axisLine={false}
            label={{ value: rightUnit, angle: 90, position: 'insideRight', offset: 8, style: { fontSize: 11, fill: '#94a3b8' } }}
          />
        )}

        <Tooltip
          labelFormatter={tooltipLabelFormatter}
          formatter={valueFormatter}
          contentStyle={{ fontSize: 12, borderRadius: 6, border: '1px solid #e2e8f0' }}
          cursor={{ stroke: '#94a3b8', strokeWidth: 1 }}
        />

        <Legend
          wrapperStyle={{ fontSize: 12, paddingTop: 4 }}
          iconType="line"
        />

        {/* Fault window shading */}
        {faultWindows.map((w, i) => (
          <ReferenceArea
            key={i}
            yAxisId="left"
            x1={w.start}
            x2={w.end}
            fill="#ef4444"
            fillOpacity={0.10}
            stroke="#ef4444"
            strokeOpacity={0.3}
            strokeDasharray="4 2"
          />
        ))}

        {/* Setpoint reference lines */}
        {setpoints.map((sp, i) => (
          <ReferenceLine
            key={i}
            yAxisId="left"
            y={sp.value}
            stroke="#64748b"
            strokeDasharray="6 3"
            label={{ value: `${sp.name} ${sp.value}`, position: 'right', fontSize: 10, fill: '#94a3b8' }}
          />
        ))}

        {/* Series lines */}
        {series.map((s) => {
          const yId = dual && s.unit === rightUnit ? 'right' : 'left'
          return (
            <Line
              key={s.name}
              yAxisId={yId}
              type="monotone"
              dataKey={s.name}
              stroke={s.color}
              strokeWidth={1.8}
              dot={false}
              activeDot={{ r: 4 }}
              isAnimationActive={false}
            />
          )
        })}
      </ComposedChart>
    </ResponsiveContainer>
  )
}
