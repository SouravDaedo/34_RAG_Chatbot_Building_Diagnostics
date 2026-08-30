/**
 * Feedback API — operator rating of Building Diagnostics Assistant answers.
 *
 * Backend endpoint: POST /feedback
 *   Body: { session_id, message_id, rating: 'correct'|'partial'|'wrong', question, answer }
 *   → write the rating to the configured local feedback store
 */
import { USE_MOCK, apiPost } from './client.js'

export async function submitFeedback({ sessionId, messageId, rating, question, answer }) {
  if (USE_MOCK) {
    console.log('[mock] feedback submitted:', { rating, question: question.slice(0, 60) })
    return { ok: true }
  }
  return apiPost('/feedback', { session_id: sessionId, message_id: messageId, rating, question, answer })
}
