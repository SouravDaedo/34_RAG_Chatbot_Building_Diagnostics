/**
 * Thin HTTP client.
 *
 * All API functions use /api/* which is proxied to the backend by:
 *   - Vite dev server (vite.config.js proxy → localhost:8000)
 *   - nginx (nginx.conf proxy → building_diagnostics_backend:8000)
 *
 * Set VITE_USE_MOCK=true in .env to bypass the backend entirely and use
 * the mock data in src/mocks/. Useful when frontend work is ahead of backend.
 */
export const USE_MOCK = import.meta.env.VITE_USE_MOCK === 'true'

export async function apiFetch(path, options = {}) {
  const res = await fetch(`/api${path}`, {
    headers: { 'Content-Type': 'application/json', ...options.headers },
    ...options,
  })
  if (!res.ok) {
    const body = await res.text().catch(() => '')
    throw new Error(`API ${path} → ${res.status}: ${body}`)
  }
  return res.json()
}

export async function apiPost(path, body) {
  return apiFetch(path, { method: 'POST', body: JSON.stringify(body) })
}
