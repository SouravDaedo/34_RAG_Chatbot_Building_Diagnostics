import { useState } from 'react'
import { submitFeedback } from '../../api/feedback.js'
import { cn } from '../../lib/utils.js'
import { ThumbsUp, Minus, ThumbsDown, CheckCircle } from 'lucide-react'

const OPTIONS = [
  { rating: 'correct', label: 'Correct',  Icon: ThumbsUp,   activeClass: 'bg-green-100 text-green-700 border-green-300' },
  { rating: 'partial', label: 'Partial',  Icon: Minus,      activeClass: 'bg-amber-100 text-amber-700 border-amber-300' },
  { rating: 'wrong',   label: 'Wrong',    Icon: ThumbsDown, activeClass: 'bg-red-100 text-red-700 border-red-300'     },
]

export default function FeedbackButtons({ sessionId, messageId, question, answer }) {
  const [selected, setSelected] = useState(null)
  const [submitting, setSubmitting] = useState(false)
  const [done, setDone] = useState(false)

  async function handleClick(rating) {
    if (selected || submitting) return
    setSelected(rating)
    setSubmitting(true)
    try {
      await submitFeedback({ sessionId, messageId, rating, question, answer })
    } catch {
      // Non-fatal: feedback submission is best-effort
    } finally {
      setSubmitting(false)
      setDone(true)
    }
  }

  if (done) {
    return (
      <div className="flex items-center gap-1 mt-2 text-xs text-slate-400">
        <CheckCircle size={11} className="text-green-500" />
        Feedback recorded
      </div>
    )
  }

  return (
    <div className="flex items-center gap-1.5 mt-2.5">
      <span className="text-[10px] text-slate-400 mr-0.5">Rate answer:</span>
      {OPTIONS.map(({ rating, label, Icon, activeClass }) => (
        <button
          key={rating}
          type="button"
          onClick={() => handleClick(rating)}
          disabled={!!selected || submitting}
          title={label}
          className={cn(
            'flex items-center gap-1 px-2 py-1 rounded border text-[11px] font-medium transition-all duration-150',
            'focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-400',
            selected === rating
              ? activeClass
              : 'border-slate-200 text-slate-400 hover:border-slate-300 hover:text-slate-600',
            (selected && selected !== rating) && 'opacity-40 cursor-default',
          )}
        >
          <Icon size={11} />
          {label}
        </button>
      ))}
    </div>
  )
}
