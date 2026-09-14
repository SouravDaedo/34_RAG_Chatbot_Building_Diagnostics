import { useState, useCallback, useRef } from 'react'
import { streamChat } from '../api/chat.js'
import { useSession } from './useSession.js'

/**
 * Chat state manager.
 *
 * messages: Array of message objects:
 *   { id, role: 'user'|'assistant', content, isStreaming, result }
 *   result holds the full API response once streaming completes:
 *     { intent, sufficiency, citations, grounding_ok, notes, chart, chart_offer }
 */
export function useChat() {
  const [messages, setMessages] = useState([])
  const [isStreaming, setIsStreaming] = useState(false)
  const cancelRef = useRef(null)
  const { sessionId, history, appendUser, appendAssistant, reset: resetSession } = useSession()

  const msgCounterRef = useRef(0)

  const send = useCallback((question) => {
    if (!question.trim() || isStreaming) return

    const userMsg = { id: `u-${++msgCounterRef.current}`, role: 'user', content: question }
    const assistantMsg = {
      id: `a-${++msgCounterRef.current}`,
      role: 'assistant',
      content: '',
      isStreaming: true,
      result: null,
      _question: question,
    }

    setMessages((prev) => [...prev, userMsg, assistantMsg])
    appendUser(question)
    setIsStreaming(true)

    let accumulated = ''

    const cancel = streamChat(
      question,
      history,
      // onToken
      (token) => {
        accumulated += token
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantMsg.id ? { ...m, content: accumulated } : m,
          ),
        )
      },
      // onDone
      (result) => {
        const finalContent = result.answer || accumulated
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantMsg.id
              ? { ...m, content: finalContent, isStreaming: false, result }
              : m,
          ),
        )
        appendAssistant(finalContent)
        setIsStreaming(false)
        cancelRef.current = null
      },
      // onError
      (err) => {
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantMsg.id
              ? { ...m, content: `Error: ${err.message}`, isStreaming: false }
              : m,
          ),
        )
        setIsStreaming(false)
        cancelRef.current = null
      },
      // onReplace — streamed answer superseded after guard verification (rare).
      // Reset the buffer to the corrected text and flag it as revised.
      (text) => {
        accumulated = text
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantMsg.id
              ? { ...m, content: accumulated, revised: true }
              : m,
          ),
        )
      },
    )

    cancelRef.current = cancel
  }, [isStreaming, history, appendUser, appendAssistant])

  const reset = useCallback(() => {
    if (cancelRef.current) cancelRef.current()
    cancelRef.current = null
    setMessages([])
    setIsStreaming(false)
    resetSession()
  }, [resetSession])

  return { messages, isStreaming, send, reset, sessionId }
}
