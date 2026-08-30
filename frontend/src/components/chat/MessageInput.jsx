import { useState, useRef, useEffect } from 'react'
import { cn } from '../../lib/utils.js'
import { Send, Loader2 } from 'lucide-react'

const PLACEHOLDER_PROMPTS = [
  'Why is the supply air temperature hunting?',
  'Show me AHU-1 cooling coil valve for the last 4 hours',
  'What caused the VAV airflow fault?',
  'Plot daily mean SAT for the past week',
  'Is the economizer working correctly?',
]

export default function MessageInput({ onSend, disabled, wrapperClassName, seamless = false }) {
  const [text, setText] = useState('')
  const textareaRef = useRef(null)
  const [placeholder, setPlaceholder] = useState(PLACEHOLDER_PROMPTS[0])
  const [focused, setFocused] = useState(false)

  // Rotate placeholder text for demo UX — pause while the user is typing
  useEffect(() => {
    if (focused) return
    let i = 0
    const id = setInterval(() => {
      i = (i + 1) % PLACEHOLDER_PROMPTS.length
      setPlaceholder(PLACEHOLDER_PROMPTS[i])
    }, 4000)
    return () => clearInterval(id)
  }, [focused])

  // Auto-resize textarea — set to minH first so rows=1 doesn't inflate scrollHeight
  useEffect(() => {
    const el = textareaRef.current
    if (!el) return
    const minH = seamless ? 36 : 40
    el.style.height = `${minH}px`
    if (el.scrollHeight > minH) {
      el.style.height = `${Math.min(el.scrollHeight, 160)}px`
    }
  }, [text, seamless])

  function submit() {
    const trimmed = text.trim()
    if (!trimmed || disabled) return
    onSend(trimmed)
    setText('')
    if (textareaRef.current) textareaRef.current.style.height = 'auto'
  }

  function handleKeyDown(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      submit()
    }
  }

  return (
    <div className={cn('flex items-center gap-2 px-4', seamless ? 'py-2' : 'py-3', wrapperClassName)}>
      <div className="flex-1 relative">
        <textarea
          ref={textareaRef}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          placeholder={placeholder}
          disabled={disabled}
          className={cn(
            'w-full resize-none rounded-xl',
            'px-3.5 text-sm text-slate-800 placeholder:text-slate-400',
            'transition-colors duration-150 overflow-y-auto',
            seamless
              ? 'py-2 border-0 bg-transparent focus:outline-none focus:ring-0'
              : 'py-2.5 border border-slate-200 bg-slate-50 focus:outline-none focus:ring-2 focus:ring-violet-400 focus:border-transparent',
            disabled && 'opacity-60 cursor-not-allowed',
          )}
          style={{ minHeight: seamless ? '36px' : '40px', maxHeight: '160px' }}
        />
      </div>
      <button
        type="button"
        onClick={submit}
        disabled={!text.trim() || disabled}
        className={cn(
          'shrink-0 w-9 h-9 flex items-center justify-center rounded-xl transition-all duration-150',
          'focus:outline-none focus-visible:ring-2 focus-visible:ring-violet-400',
          !text.trim() || disabled
            ? 'bg-slate-100 text-slate-300 cursor-not-allowed'
            : 'bg-violet-600 text-white hover:bg-violet-700 shadow-sm hover:shadow',
        )}
      >
        {disabled ? (
          <Loader2 size={15} className="animate-spin" />
        ) : (
          <Send size={15} />
        )}
      </button>
    </div>
  )
}
