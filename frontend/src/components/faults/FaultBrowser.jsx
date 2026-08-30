import { useState, useMemo, useEffect } from 'react'
import { useFaults } from '../../hooks/useFaults.js'
import FaultCard from './FaultCard.jsx'
import { cn } from '../../lib/utils.js'
import { RefreshCw, AlertCircle, Building2 } from 'lucide-react'
import { formatFaultTime } from '../../lib/utils.js'

// Returns start-of-day epoch ms so comparisons work across month boundaries
function faultEpoch(fault) {
  const d = new Date(fault.start_time)
  d.setHours(0, 0, 0, 0)
  return d.getTime()
}

function fmtSliderDate(epochMs) {
  return new Date(epochMs).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
}

const DAY_MS = 86_400_000

export default function FaultBrowser({ selectedFaultId, onFaultSelect }) {
  const { faults, loading, error, refresh, lastRefresh } = useFaults()
  const [equipFilter, setEquipFilter] = useState('all')
  const [fromDay, setFromDay] = useState(0)
  const [toDay, setToDay] = useState(DAY_MS * 31)

  const equipNames = [...new Set(faults.map((f) => f.equipment_name))].sort()

  // Derive slider bounds from loaded data; reset to full range on data change
  const dayMin = useMemo(() => faults.length ? Math.min(...faults.map(faultEpoch)) : 0, [faults])
  const dayMax = useMemo(() => faults.length ? Math.max(...faults.map(faultEpoch)) : DAY_MS * 31, [faults])
  useEffect(() => {
    setFromDay(dayMin)
    setToDay(dayMax)
  }, [dayMin, dayMax])

  const inRange = (f) => {
    const d = faultEpoch(f)
    return d >= fromDay && d <= toDay
  }

  const visible = faults
    .filter((f) => equipFilter === 'all' || f.equipment_name === equipFilter)
    .filter(inRange)
    .sort((a, b) => new Date(b.start_time) - new Date(a.start_time))

  const equipCount = (name) =>
    faults.filter((f) => (name === 'all' || f.equipment_name === name) && inRange(f)).length

  function handleFromChange(e) {
    const v = Math.min(+e.target.value, toDay - DAY_MS)
    setFromDay(v)
  }
  function handleToChange(e) {
    const v = Math.max(+e.target.value, fromDay + DAY_MS)
    setToDay(v)
  }

  const range = dayMax - dayMin || 1  // guard div-by-zero when all faults on same day
  const fromPct = ((fromDay - dayMin) / range) * 100
  const toPct = ((toDay - dayMin) / range) * 100
  const isFullRange = fromDay === dayMin && toDay === dayMax

  return (
    <aside className="flex flex-col h-full bg-slate-50 border-r border-slate-200">
      {/* Panel header */}
      <div className="px-4 pt-4 pb-3 shrink-0">
        <div className="flex items-center justify-between mb-2.5">
          <div className="flex items-center gap-2">
            <Building2 size={15} className="text-violet-600" />
            <h2 className="text-sm font-semibold text-slate-800">Active Faults</h2>
            {faults.length > 0 && (
              <span className="bg-red-500 text-white text-[10px] font-bold rounded-full px-1.5 py-0.5 leading-none">
                {faults.length}
              </span>
            )}
          </div>
          <button
            onClick={refresh}
            disabled={loading}
            title="Refresh fault list"
            className={cn(
              'p-1.5 rounded text-slate-400 hover:text-slate-600 hover:bg-slate-100 transition-colors',
              loading && 'animate-spin',
            )}
          >
            <RefreshCw size={13} />
          </button>
        </div>

        {/* Equipment filter */}
        {equipNames.length > 1 && (
          <div className="flex flex-wrap gap-1 mb-3">
            <FilterPill label="All" count={equipCount('all')} active={equipFilter === 'all'} onClick={() => setEquipFilter('all')} />
            {equipNames.map((name) => (
              <FilterPill key={name} label={name} count={equipCount(name)} active={equipFilter === name} onClick={() => setEquipFilter(name)} />
            ))}
          </div>
        )}

        {/* Date range slider */}
        <div className="px-0.5">
          <div className="flex justify-between items-center mb-1.5">
            <span className="text-[9px] font-medium text-slate-500 uppercase tracking-wide">Date range</span>
            <span className="text-[9px] text-slate-400">
              {isFullRange ? 'All' : `${fmtSliderDate(fromDay)} – ${fmtSliderDate(toDay)}`}
            </span>
          </div>
          <div className="relative h-5">
            {/* Track background — explicitly centered */}
            <div className="absolute top-1/2 -translate-y-1/2 w-full h-1 bg-slate-200 rounded-full pointer-events-none" />
            {/* Active range fill — explicitly centered */}
            <div
              className="absolute top-1/2 -translate-y-1/2 h-1 bg-violet-400 rounded-full pointer-events-none"
              style={{ left: `${fromPct}%`, right: `${100 - toPct}%` }}
            />
            {/* From thumb — explicitly centered so UA height doesn't shift it */}
            <input
              type="range"
              min={dayMin} max={dayMax} value={fromDay}
              onChange={handleFromChange}
              className="range-thumb absolute w-full"
              style={{ top: '50%', transform: 'translateY(-50%)', zIndex: fromDay > dayMax - DAY_MS * 3 ? 5 : 3 }}
            />
            {/* To thumb */}
            <input
              type="range"
              min={dayMin} max={dayMax} value={toDay}
              onChange={handleToChange}
              className="range-thumb absolute w-full"
              style={{ top: '50%', transform: 'translateY(-50%)', zIndex: 4 }}
            />
          </div>
          <div className="flex justify-between mt-1">
            <span className="text-[8px] text-slate-300">{fmtSliderDate(dayMin)}</span>
            <span className="text-[8px] text-slate-300">{fmtSliderDate(dayMax)}</span>
          </div>
        </div>
      </div>

      {/* Fault list */}
      <div className="flex-1 overflow-y-auto slim-scroll px-3 py-2 space-y-1.5">
        {error && (
          <div className="flex items-center gap-2 px-3 py-2 bg-red-50 border border-red-200 rounded-lg text-xs text-red-700">
            <AlertCircle size={12} />
            {error}
          </div>
        )}

        {!loading && !error && visible.length === 0 && (
          <div className="flex flex-col items-center justify-center py-12 text-center">
            <div className="w-10 h-10 rounded-full bg-green-100 flex items-center justify-center mb-3">
              <span className="text-lg">✓</span>
            </div>
            <p className="text-sm font-medium text-slate-600">No active faults</p>
            <p className="text-xs text-slate-400 mt-1">All systems nominal</p>
          </div>
        )}

        {loading && faults.length === 0 && (
          <div className="space-y-2">
            {[1, 2, 3].map((i) => (
              <div key={i} className="h-16 bg-slate-200 animate-pulse rounded-lg" />
            ))}
          </div>
        )}

        {visible.map((fault) => (
          <FaultCard
            key={fault.log_id}
            fault={fault}
            isSelected={fault.log_id === selectedFaultId}
            onClick={onFaultSelect}
          />
        ))}
      </div>

      {/* Footer */}
      {lastRefresh && (
        <div className="px-4 py-2 border-t border-slate-200 text-[10px] text-slate-400 shrink-0">
          Updated {formatFaultTime(lastRefresh.toISOString())} · auto-refresh 5 min
        </div>
      )}
    </aside>
  )
}

function FilterPill({ label, count, active, onClick }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        'flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-medium transition-colors',
        active
          ? 'bg-violet-600 text-white'
          : 'bg-slate-200 text-slate-500 hover:bg-slate-300',
      )}
    >
      {label}
      {count != null && (
        <span className={cn(
          'rounded-full px-1 leading-none',
          active ? 'bg-violet-500 text-white' : 'bg-slate-300 text-slate-500',
        )}>
          {count}
        </span>
      )}
    </button>
  )
}
