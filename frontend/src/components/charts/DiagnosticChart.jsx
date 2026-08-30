/**
 * DiagnosticChart — dispatcher that picks the right chart type from the payload.
 *
 * chart_type field in payload:
 *   'multiline'  → MultiLineChart (default)
 *   'deviation'  → DeviationChart
 *   'step'       → StepChart
 *   'daily_bar'  → DailyBarChart
 *
 * If chart_type is absent, detectChartType() infers from data shape.
 */
import MultiLineChart from './MultiLineChart.jsx'
import DeviationChart from './DeviationChart.jsx'
import StepChart from './StepChart.jsx'
import DailyBarChart from './DailyBarChart.jsx'
import { detectChartType } from './chartUtils.js'

export default function DiagnosticChart({ payload }) {
  if (!payload) return null

  const type = detectChartType(payload)

  return (
    <div className="mt-3 mb-1 rounded-lg border border-slate-200 bg-white p-3">
      {type === 'deviation'  && <DeviationChart payload={payload} />}
      {type === 'step'       && <StepChart payload={payload} />}
      {type === 'daily_bar'  && <DailyBarChart payload={payload} />}
      {(type === 'multiline' || !['deviation','step','daily_bar'].includes(type)) && (
        <MultiLineChart payload={payload} />
      )}
      <ChartMeta payload={payload} />
    </div>
  )
}

function ChartMeta({ payload }) {
  const hasFaultWindows = payload.fault_windows?.length > 0
  return (
    <div className="mt-2 flex flex-wrap gap-3 text-[11px] text-slate-400">
      {hasFaultWindows && (
        <span className="flex items-center gap-1">
          <span className="inline-block w-3 h-2 rounded-sm bg-red-200 border border-red-300" />
          Fault window
        </span>
      )}
      {payload.setpoints?.map((sp) => (
        <span key={sp.name} className="flex items-center gap-1">
          <span className="inline-block w-4 border-t-2 border-dashed border-slate-400" />
          {sp.name} ({sp.value})
        </span>
      ))}
      <span className="ml-auto">
        {payload.series?.length} series · {payload.series?.[0]?.data?.length ?? 0} pts
      </span>
    </div>
  )
}
