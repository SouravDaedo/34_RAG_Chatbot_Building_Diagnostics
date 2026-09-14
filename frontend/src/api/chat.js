/**
 * Chat API — supports both synchronous POST and SSE streaming.
 *
 * Backend endpoint (current): POST /chat  →  ChatResponse (non-streaming)
 * Backend endpoint (W7 target): POST /chat/stream  →  SSE tokens + final payload
 *
 * The frontend always tries SSE first; falls back to the synchronous endpoint if
 * the stream endpoint returns 404 (backend not yet upgraded).
 *
 * When VITE_USE_MOCK=true, a simulated stream is used instead.
 */
import { USE_MOCK } from './client.js'
import { MOCK_RESPONSES, DEFAULT_MOCK_RESPONSE } from '../mocks/chat.js'

/**
 * Send a question (with optional session history) and stream the response.
 *
 * @param {string} question
 * @param {Array<{role,content}>} history  Prior turns for multi-turn context
 * @param {(token: string) => void} onToken   Called with each streamed token
 * @param {(result: object) => void} onDone   Called with the final payload
 * @param {(err: Error) => void} [onError]    Called on unrecoverable error
 * @param {(text: string) => void} [onReplace] Called when the streamed answer is
 *   superseded after hallucination-guard verification (real-streaming mode only);
 *   the argument is the full corrected answer, which replaces what was streamed.
 * @returns {() => void}  Cleanup / abort function
 */
export function streamChat(question, history, onToken, onDone, onError, onReplace) {
  if (USE_MOCK) {
    return mockStream(question, onToken, onDone)
  }

  const controller = new AbortController()

  const run = async () => {
    // Try SSE stream endpoint first
    try {
      const res = await fetch('/api/chat/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question, history }),
        signal: controller.signal,
      })

      if (res.status === 404) {
        // Backend SSE not yet implemented — fall back to synchronous endpoint
        await syncChat(question, history, onToken, onDone, controller.signal)
        return
      }

      if (!res.ok) throw new Error(`stream error: ${res.status}`)

      // Parse SSE: each line is "data: <json>\n"
      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''

      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n')
        buffer = lines.pop() // keep incomplete last line

        for (const line of lines) {
          if (!line.startsWith('data: ')) continue
          const payload = line.slice(6).trim()
          if (payload === '[DONE]') continue
          try {
            const parsed = JSON.parse(payload)
            if (parsed.token) {
              onToken(parsed.token)
            } else if (parsed.replace !== undefined) {
              onReplace?.(parsed.replace)
            } else if (parsed.done) {
              onDone(parsed)
            }
          } catch {
            // ignore malformed SSE lines
          }
        }
      }
    } catch (err) {
      if (err.name === 'AbortError') return
      // Only fall back to sync on a network-level failure (TypeError).
      // Server errors (4xx/5xx) are real failures — surface them via onError.
      if (err instanceof TypeError) {
        try {
          await syncChat(question, history, onToken, onDone, controller.signal)
        } catch (syncErr) {
          if (syncErr.name !== 'AbortError') onError?.(syncErr)
        }
        return
      }
      onError?.(err)
    }
  }

  run()
  return () => controller.abort()
}

async function syncChat(question, history, onToken, onDone, signal) {
  const res = await fetch('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question, history }),
    signal,
  })
  if (!res.ok) throw new Error(`chat error: ${res.status}`)
  const data = await res.json()
  // Simulate streaming by yielding the full answer in one token
  onToken(data.answer)
  onDone(data)
}

// ── Mock streaming ─────────────────────────────────────────────────────────────

function mockStream(question, onToken, onDone) {
  const q = question.toLowerCase()
  let mock = DEFAULT_MOCK_RESPONSE
  for (const [key, value] of Object.entries(MOCK_RESPONSES)) {
    if (q.includes(key.toLowerCase())) {
      mock = value
      break
    }
  }

  const tokens = mock.answer.split(/(?<=\s)/)  // split on whitespace boundaries
  let i = 0
  let cancelled = false

  const tick = () => {
    if (cancelled || i >= tokens.length) {
      if (!cancelled) onDone(mock)
      return
    }
    onToken(tokens[i++])
    // Vary delay: 10–40ms per token to simulate real streaming feel
    const delay = 10 + Math.random() * 30
    setTimeout(tick, delay)
  }

  setTimeout(tick, 300)  // initial thinking pause

  return () => { cancelled = true }
}
