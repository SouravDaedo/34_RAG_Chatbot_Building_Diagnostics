import { cn } from '../../lib/utils.js'
import { X, BookOpen, FileText } from 'lucide-react'

// ── parsing ───────────────────────────────────────────────────────────────────

function parseCitation(str) {
  if (!str || typeof str !== 'string') return { prefix: 'unknown', id: str, ts: null }
  const atIdx = str.indexOf('@')
  const ts = atIdx >= 0 ? str.slice(atIdx + 1) : null
  const base = atIdx >= 0 ? str.slice(0, atIdx) : str
  const colonIdx = base.indexOf(':')
  if (colonIdx < 0) return { prefix: 'unknown', id: str, ts: null }
  return { prefix: base.slice(0, colonIdx), id: base.slice(colonIdx + 1), ts }
}

// Group a flat citations array into { prefix → [raw strings] }
function groupCitations(citations) {
  const groups = {}
  for (const c of citations ?? []) {
    const { prefix } = parseCitation(c)
    ;(groups[prefix] = groups[prefix] ?? []).push(c)
  }
  return groups
}

// ── group definitions ─────────────────────────────────────────────────────────

const GROUP_META = {
  event: {
    title: (n) => `Fault Event${n > 1 ? 's' : ''} · ${n} row${n > 1 ? 's' : ''}`,
    sub:   ()  => 'fault_event table',
    ids:   (items) => items.map((c) => parseCitation(c).id).join(', '),
    source: 'rds',
    Icon: BookOpen,
    color: 'text-red-400',
  },
  topic: {
    title: (n) => `Sensor Point${n > 1 ? 's' : ''} · ${n} point${n > 1 ? 's' : ''}`,
    sub:   (items) => {
      const tss = items.map((c) => parseCitation(c).ts).filter(Boolean)
      return tss.length
        ? `topics table  ·  ${tss[0].slice(0, 16).replace('T', ' ')} UTC`
        : 'topics table'
    },
    ids:   (items) => items.map((c) => parseCitation(c).id).join(', '),
    source: 'rds',
    Icon: BookOpen,
    color: 'text-blue-400',
  },
  fault_context: {
    title: (n) => `Fault Context · ${n} doc${n > 1 ? 's' : ''}`,
    sub:   ()  => 'fault_context collection',
    ids:   (items) => items.map((c) => parseCitation(c).id).join(', '),
    source: 'qdrant',
    Icon: BookOpen,
    color: 'text-orange-400',
  },
  fault_guidance: {
    title: (n) => `Fault Guidance · ${n} doc${n > 1 ? 's' : ''}`,
    sub:   ()  => 'fault_guidance collection',
    ids:   (items) => items.map((c) => parseCitation(c).id).join(', '),
    source: 'qdrant',
    Icon: BookOpen,
    color: 'text-violet-400',
  },
  equipment: {
    title: (n) => `Equipment Doc${n > 1 ? 's' : ''} · ${n}`,
    sub:   ()  => 'equipment collection',
    ids:   (items) => items.map((c) => parseCitation(c).id).join(', '),
    source: 'qdrant',
    Icon: BookOpen,
    color: 'text-slate-400',
  },
  point: {
    title: (n) => `Point Doc${n > 1 ? 's' : ''} · ${n}`,
    sub:   ()  => 'point collection',
    ids:   (items) => items.map((c) => parseCitation(c).id).join(', '),
    source: 'qdrant',
    Icon: BookOpen,
    color: 'text-teal-400',
  },
  ts_summary: {
    title: (n) => `Daily Summar${n > 1 ? 'ies' : 'y'} · ${n}`,
    sub:   ()  => 'ts_summary collection',
    ids:   (items) => items.map((c) => parseCitation(c).id).join(', '),
    source: 'qdrant',
    Icon: BookOpen,
    color: 'text-emerald-400',
  },
}

// ── group card ────────────────────────────────────────────────────────────────

function CitationGroup({ prefix, items, citationScores = {} }) {
  const meta = GROUP_META[prefix] ?? {
    title: (n) => `Unknown · ${n}`,
    sub:   ()  => `prefix "${prefix}"`,
    ids:   (items) => items.join(', '),
    source: 'unknown',
    Icon: BookOpen,
    color: 'text-slate-400',
  }
  const { title, sub, ids, source, Icon, color } = meta
  const n = items.length
  const isRDS    = source === 'rds'
  const isQdrant = source === 'qdrant'
  // Qdrant groups: score comes from the payload (backend cosine similarity)
  const score = isQdrant ? (citationScores[items[0]] ?? null) : null

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-3 space-y-1.5">
      {/* Row 1: icon + title + source chip */}
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className={cn('shrink-0', color)}>
            <Icon size={12} />
          </span>
          <span className="text-xs font-semibold text-slate-800">{title(n)}</span>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          {score != null && (
            <span className="text-[10px] text-slate-400">~{(score * 100).toFixed(0)}% relevance</span>
          )}
          <span className={cn(
            'text-[10px] px-1.5 py-0.5 rounded uppercase tracking-wide font-medium',
            isRDS    ? 'bg-blue-50 text-blue-600'    :
            isQdrant ? 'bg-violet-50 text-violet-600' :
                       'bg-slate-100 text-slate-400',
          )}>
            {isRDS ? 'RDS' : isQdrant ? 'Qdrant' : '?'}
          </span>
        </div>
      </div>

      {/* Row 2: sub-label */}
      <p className="text-[10px] text-slate-400 leading-snug">{sub(items)}</p>

      {/* Row 3: IDs — primary info, larger */}
      <p className="text-xs font-mono text-slate-600 font-medium truncate" title={items.join(' · ')}>
        {ids(items)}
      </p>
    </div>
  )
}

// ── drawer ────────────────────────────────────────────────────────────────────

export default function CitationDrawer({ citations, citationScores = {}, onClose }) {
  const groups = groupCitations(citations)
  const groupEntries = Object.entries(groups)
  const total = citations?.length ?? 0

  return (
    <aside className="flex flex-col h-full bg-slate-50 border-l border-slate-200 transition-all duration-200">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3 border-b border-slate-200 bg-white shrink-0">
        <div className="flex items-center gap-2">
          <BookOpen size={14} className="text-violet-500" />
          <h3 className="text-sm font-semibold text-slate-800">Sources</h3>
          {total > 0 && (
            <span className="text-[10px] bg-violet-100 text-violet-700 px-1.5 py-0.5 rounded-full font-medium">
              {total}
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          className="p-1 rounded hover:bg-slate-100 text-slate-400 hover:text-slate-600 transition-colors"
          title="Close citation drawer"
        >
          <X size={14} />
        </button>
      </div>

      {/* Group list */}
      <div className="flex-1 overflow-y-auto slim-scroll px-3 py-3 space-y-2">
        {!total ? (
          <div className="flex flex-col items-center justify-center py-16 text-center">
            <FileText size={24} className="text-slate-300 mb-3" />
            <p className="text-sm text-slate-500">No citations yet</p>
            <p className="text-xs text-slate-400 mt-1">
              Citations appear here after Building Diagnostics Assistant answers a question
            </p>
          </div>
        ) : (
          groupEntries.map(([prefix, items]) => (
            <CitationGroup key={prefix} prefix={prefix} items={items} citationScores={citationScores} />
          ))
        )}
      </div>

      {/* Footer */}
      {total > 0 && (
        <div className="px-4 py-2.5 border-t border-slate-200 text-[10px] text-slate-400 shrink-0 leading-relaxed">
          <p><span className="text-blue-500 font-medium">RDS</span> = rows from PostgreSQL.</p>
          <p><span className="text-violet-500 font-medium">Qdrant</span> = vector knowledge docs.</p>
        </div>
      )}
    </aside>
  )
}
