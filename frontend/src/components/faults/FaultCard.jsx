import { cn } from '../../lib/utils.js'
import { formatFaultTime, faultInvestigationPrompt } from '../../lib/utils.js'
import { Clock, ChevronRight } from 'lucide-react'

export default function FaultCard({ fault, isSelected, onClick }) {
  const prompt = faultInvestigationPrompt(fault)

  return (
    <button
      type="button"
      onClick={() => onClick?.(fault, prompt)}
      title={fault.fault_description}
      className={cn(
        'w-full text-left px-3 py-2.5 rounded-lg border transition-all duration-150',
        'hover:shadow-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-400',
        isSelected
          ? 'border-violet-400 bg-violet-50 shadow-sm'
          : 'border-transparent bg-white hover:border-slate-200 hover:bg-slate-50',
      )}
    >
      {/* Header: equipment name + arrow */}
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <span className="text-[10px] font-medium text-slate-400 uppercase tracking-wide">
            {fault.equipment_name}
          </span>
          <p className="text-sm font-semibold text-slate-800 leading-tight line-clamp-1 mt-0.5"
             title={fault.short_fault_name}>
            {fault.short_fault_name}
          </p>
        </div>
        <ChevronRight
          size={14}
          className={cn(
            'mt-1 shrink-0 transition-colors',
            isSelected ? 'text-violet-500' : 'text-slate-300',
          )}
        />
      </div>

      {/* DB field: value pairs */}
      <div className="mt-1.5 flex items-center gap-2 text-[10px] font-mono text-slate-500">
        <span><span className="text-slate-400">fault_id:</span> {fault.fault_id}</span>
        <span className="text-slate-300">·</span>
        <span><span className="text-slate-400">event:</span> #{fault.event_id}</span>
      </div>

      {/* Timestamp */}
      <div className="mt-1.5 flex items-center gap-1 text-[10px] text-slate-400">
        <Clock size={10} />
        {formatFaultTime(fault.start_time)}
      </div>
    </button>
  )
}
