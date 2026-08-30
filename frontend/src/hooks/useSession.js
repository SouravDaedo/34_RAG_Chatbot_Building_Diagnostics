import { useState, useCallback } from 'react'

let _sessionCounter = 0

/**
 * Manages multi-turn session state.
 * Each conversation has a unique sessionId and a growing history array
 * that is sent with each chat request for conversational context.
 */
export function useSession() {
  const [sessionId] = useState(() => `session-${Date.now()}-${++_sessionCounter}`)

  // history: [{role: 'user'|'assistant', content: string}]
  const [history, setHistory] = useState([])

  const appendUser = useCallback((content) => {
    setHistory((prev) => [...prev, { role: 'user', content }])
  }, [])

  const appendAssistant = useCallback((content) => {
    setHistory((prev) => [...prev, { role: 'assistant', content }])
  }, [])

  const reset = useCallback(() => {
    setHistory([])
  }, [])

  return { sessionId, history, appendUser, appendAssistant, reset }
}
