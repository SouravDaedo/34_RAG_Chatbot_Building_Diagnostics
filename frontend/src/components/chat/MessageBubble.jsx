import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { cn } from '../../lib/utils.js'
import DiagnosticChart from '../charts/DiagnosticChart.jsx'
import FeedbackButtons from './FeedbackButtons.jsx'
import { Bot, User, BookOpen } from 'lucide-react'

const INTENT_LABELS = {
  fdd_fault_explain:   'Investigation',
  trend:               'Chart',
  point_value:         'Point value',
  stats:               'Statistics',
  setpoint_compliance: 'Setpoint check',
  fault_lookup:        'Fault count',
  fault_count:         'Fault count',
  equipment_info:      'Equipment',
  i_dont_know:         'Declined',
  unknown:             'Unknown',
}

const SUFFICIENCY_MAP = {
  conclusive:   { cls: 'text-green-700', label: 'Conclusive' },
  suggestive:   { cls: 'text-amber-600', label: 'Suggestive' },
  insufficient: { cls: 'text-red-600',   label: 'Insufficient' },
  decline:      { cls: 'text-slate-500', label: 'Declined' },
  sufficient:   { cls: 'text-green-700', label: 'Conclusive' },
  partial:      { cls: 'text-amber-600', label: 'Suggestive' },
}

function ResultMeta({ result }) {
  if (!result) return null
  const intent = result.intent ? (INTENT_LABELS[result.intent] ?? result.intent) : null
  const suf    = result.sufficiency ? (SUFFICIENCY_MAP[result.sufficiency.toLowerCase()] ?? { cls: 'text-slate-500', label: result.sufficiency }) : null

  if (!intent && !suf && result.grounding_ok !== false) return null

  return (
    <div className="flex items-center gap-2 mb-2.5 text-[11px] text-slate-400">
      {intent && (
        <span>intent: <span className="text-slate-600 font-medium">{intent}</span></span>
      )}
      {intent && suf && <span>·</span>}
      {suf && (
        <span title="How complete the retrieved data was to answer this question">
          data: <span className={cn('font-medium', suf.cls)}>{suf.label}</span>
        </span>
      )}
      {result.grounding_ok === false && (
        <>
          <span>·</span>
          <span className="text-red-500" title="Answer could not be fully verified against source data">⚠ grounding issue</span>
        </>
      )}
    </div>
  )
}

export default function MessageBubble({ message, sessionId, onCitationOpen, onFollowup, isLatest }) {
  const { id, role, content, isStreaming, result } = message
  const isUser = role === 'user'

  if (isUser) {
    return (
      <div className="flex justify-end">
        <div className="flex items-end gap-2 max-w-[78%]">
          <div className="bg-violet-600 text-white rounded-2xl rounded-br-sm px-4 py-2.5 text-sm leading-relaxed shadow-sm">
            {content}
          </div>
          <div className="shrink-0 w-7 h-7 rounded-full bg-slate-200 flex items-center justify-center mb-0.5">
            <User size={13} className="text-slate-500" />
          </div>
        </div>
      </div>
    )
  }

  // Assistant message
  return (
    <div className="flex justify-start">
      <div className="flex items-start gap-2 max-w-[90%]">
        <div className="shrink-0 w-7 h-7 rounded-full bg-violet-100 flex items-center justify-center mt-0.5">
          <Bot size={13} className="text-violet-600" />
        </div>
        <div className="flex-1 min-w-0">
          <div className={cn(
            'bg-white border border-slate-200 rounded-2xl rounded-tl-sm px-4 py-3 shadow-sm',
            isStreaming && 'border-violet-200',
          )}>
            {/* Intent + data sufficiency */}
            <ResultMeta result={result} />

            {/* Main answer text with markdown */}
            <div className="prose prose-sm max-w-none text-slate-800 prose-headings:text-slate-800 prose-a:text-violet-600">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{content || ''}</ReactMarkdown>
            </div>

            {/* Streaming cursor */}
            {isStreaming && (
              <span className="inline-flex gap-0.5 ml-1 align-middle">
                <span className="typing-dot" />
                <span className="typing-dot" style={{ animationDelay: '0.15s' }} />
                <span className="typing-dot" style={{ animationDelay: '0.30s' }} />
              </span>
            )}

            {/* Chart — data-chart-msg lets PDF export grab the rendered SVG */}
            {result?.chart && (
              <div data-chart-msg={id}>
                <DiagnosticChart payload={result.chart} />
              </div>
            )}

            {result?.chart_offer && !isStreaming && isLatest && onFollowup && (
              <div className="mt-3 flex gap-2">
                <button
                  type="button"
                  onClick={() => onFollowup('yes')}
                  className="px-3 py-1 rounded-lg text-xs font-medium bg-violet-600 text-white hover:bg-violet-700"
                >
                  Yes, show graphs
                </button>
                <button
                  type="button"
                  onClick={() => onFollowup('no')}
                  className="px-3 py-1 rounded-lg text-xs font-medium border border-slate-200 text-slate-600 hover:bg-slate-50"
                >
                  No thanks
                </button>
              </div>
            )}

            {/* Citations link */}
            {result?.citations?.length > 0 && (
              <button
                type="button"
                onClick={() => onCitationOpen?.(result.citations, result.citation_scores)}
                className="mt-2.5 flex items-center gap-1 text-xs text-violet-600 hover:text-violet-800 hover:underline"
              >
                <BookOpen size={11} />
                {result.citations.length} source{result.citations.length !== 1 ? 's' : ''} — view
              </button>
            )}
          </div>

          {/* Feedback buttons below the bubble */}
          {!isStreaming && content && (
            <FeedbackButtons
              sessionId={sessionId}
              messageId={id}
              question={message._question}
              answer={content}
            />
          )}
        </div>
      </div>
    </div>
  )
}
