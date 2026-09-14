import { useEffect, useRef } from 'react'
import { useChat } from '../../hooks/useChat.js'
import MessageBubble from './MessageBubble.jsx'
import MessageInput from './MessageInput.jsx'
import { exportReport } from '../../api/report.js'
import { cn } from '../../lib/utils.js'
import { RotateCcw, FileDown, Bot } from 'lucide-react'

export default function ChatPanel({ prefillQuestion, onCitationOpen }) {
  const { messages, isStreaming, send, reset, sessionId } = useChat()
  const bottomRef = useRef(null)
  const prevPrefill = useRef(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  useEffect(() => {
    if (prefillQuestion && prefillQuestion !== prevPrefill.current) {
      prevPrefill.current = prefillQuestion
      send(prefillQuestion)
    }
  }, [prefillQuestion, send])

  useEffect(() => {
    const last = messages.at(-1)
    if (last?.role === 'assistant' && !last.isStreaming && last.result?.citations?.length > 0) {
      onCitationOpen?.(last.result.citations, last.result.citation_scores)
    }
  }, [messages])

  async function handleExport() {
    // Send a lean transcript + the rendered chart SVGs (in chart-message order)
    // so the PDF's charts match exactly what's on screen.
    const exportMessages = messages.map((m) => ({
      role: m.role,
      content: m.content,
      has_chart: !!m.result?.chart,
    }))
    const chartSvgs = []
    for (const m of messages) {
      if (!m.result?.chart) continue
      const svgEl = document.querySelector(`[data-chart-msg="${m.id}"] svg`)
      chartSvgs.push(svgEl ? new XMLSerializer().serializeToString(svgEl) : '')
    }
    await exportReport({ sessionId, messages: exportMessages, chartSvgs })
  }

  const hasMessages = messages.length > 0

  return (
    <section className="flex flex-col h-full bg-white overflow-hidden">
      {/* Toolbar — only once a conversation has started */}
      {hasMessages && (
        <div className="flex items-center justify-end px-4 py-2 border-b border-slate-100 bg-white shrink-0">
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={handleExport}
              disabled={isStreaming}
              title="Export PDF report"
              className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-medium text-slate-500 hover:text-slate-700 hover:bg-slate-100 transition-colors disabled:opacity-40"
            >
              <FileDown size={13} />
              Export PDF
            </button>
            <button
              type="button"
              onClick={reset}
              disabled={isStreaming}
              title="New conversation"
              className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-medium text-slate-500 hover:text-slate-700 hover:bg-slate-100 transition-colors disabled:opacity-40"
            >
              <RotateCcw size={13} />
              New session
            </button>
          </div>
        </div>
      )}

      {hasMessages ? (
        <>
          <div className="flex-1 overflow-y-auto slim-scroll px-4 py-4 space-y-4">
            {messages.map((msg, i) => (
              <MessageBubble
                key={msg.id}
                message={msg}
                sessionId={sessionId}
                onCitationOpen={onCitationOpen}
                onFollowup={send}
                isLatest={i === messages.length - 1}
              />
            ))}
            <div ref={bottomRef} />
          </div>
          <MessageInput
            onSend={send}
            disabled={isStreaming}
            wrapperClassName="border-t border-slate-100 bg-white"
          />
        </>
      ) : (
        <WelcomeScreen onSend={send} disabled={isStreaming} />
      )}
    </section>
  )
}

function WelcomeScreen({ onSend, disabled }) {
  const STARTERS = [
    { text: 'What caused the SAT hunting fault on AHU_1-0 on 2 July 2025?',          tag: 'Investigation' },
    { text: 'Chart the zone temperature and damper position for VAV_1-1 during 18 to 20 July 2025', tag: 'Chart' },
    { text: 'What caused the supply air temperature fault on AHU_1-0 on 4 July 2025?', tag: 'Investigation' },
    { text: 'Plot the discharge air temperature on AHU_1-0 from 1 to 7 July 2025',    tag: 'Chart' },
  ]

  return (
    <div className="flex-1 flex flex-col items-center justify-center px-8 py-10">
      {/* Branding */}
      <div className="w-12 h-12 rounded-full bg-gradient-to-br from-violet-500 to-violet-700 flex items-center justify-center shadow-lg mb-4">
        <Bot size={20} className="text-white" />
      </div>
      <h3 className="text-lg font-semibold text-slate-800 mb-5">Ask Building Diagnostics Assistant anything</h3>

      {/* Input — immediately below heading */}
      <div className="w-full max-w-xl mb-6">
        <MessageInput
          onSend={onSend}
          disabled={disabled}
          seamless
          wrapperClassName="bg-white rounded-2xl border border-slate-200 shadow-sm"
        />
      </div>

      {/* Example suggestions — no icons, muted, secondary */}
      <div className="grid grid-cols-2 gap-1.5 w-full max-w-xl">
        {STARTERS.map((s) => (
          <button
            key={s.text}
            type="button"
            onClick={() => onSend(s.text)}
            className={cn(
              'flex flex-col gap-1 px-2.5 py-2 rounded-lg border border-slate-100 bg-slate-50',
              'text-left hover:border-slate-300 hover:bg-slate-100 transition-colors duration-150',
              'focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-400',
            )}
          >
            <span className="text-[11px] text-slate-500 leading-snug line-clamp-2">{s.text}</span>
            <span className="text-[9px] text-slate-400 uppercase tracking-wide">{s.tag}</span>
          </button>
        ))}
      </div>
    </div>
  )
}
