/**
 * Report export API — generate a PDF diagnostic report via WeasyPrint.
 *
 * Backend endpoint (W7): POST /report
 *   Body: { session_id, messages, chart_svgs }
 *   → PDF blob (Content-Type: application/pdf)
 *
 * chart_svgs are the frontend's own serialized Recharts <svg> markup (in the
 * order of the chart-bearing assistant messages), so the PDF's charts look
 * identical to the chat UI.
 *
 * The frontend triggers a browser download of the returned PDF blob.
 */
import { USE_MOCK } from './client.js'

export async function exportReport({ sessionId, messages, chartSvgs }) {
  if (USE_MOCK) {
    alert('[mock] PDF export — backend not yet connected.\n\nWhen wired up this will download a WeasyPrint-generated PDF with the fault summary, charts, and root cause analysis.')
    return
  }

  const res = await fetch('/api/report', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, messages, chart_svgs: chartSvgs }),
  })

  if (!res.ok) throw new Error(`report error: ${res.status}`)

  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `building-diagnostics-report-${sessionId ?? 'session'}.pdf`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  setTimeout(() => URL.revokeObjectURL(url), 100)
}
