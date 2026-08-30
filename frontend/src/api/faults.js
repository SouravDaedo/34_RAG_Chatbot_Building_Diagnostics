/**
 * Faults API — active fault browser.
 *
 * Backend endpoint (W7): GET /faults/active
 *   → SELECT fe.*, fi.short_fault_name, fi.severity, e.name AS equipment_name
 *     FROM fault_event fe
 *     JOIN equipment_details e ON e.equipment_id = fe.equipment_id
 *     LEFT JOIN fault_information fi ON fi.fault_id = fe.fault_id
 *     WHERE fe.end_time IS NULL
 *     ORDER BY fi.severity DESC, fe.start_time DESC
 *
 * When VITE_USE_MOCK=true returns mock data without hitting the backend.
 */
import { USE_MOCK, apiFetch } from './client.js'
import { MOCK_ACTIVE_FAULTS } from '../mocks/faults.js'

// Demo lever: the backend defaults to genuinely-active faults (end_time IS NULL),
// but the current DB snapshot has them all closed. Set VITE_INCLUDE_CLOSED_FAULTS
// =false to show only truly-active faults; default (true) populates the browser.
const INCLUDE_CLOSED = import.meta.env.VITE_INCLUDE_CLOSED_FAULTS !== 'false'

export async function getActiveFaults() {
  if (USE_MOCK) return MOCK_ACTIVE_FAULTS
  return apiFetch(INCLUDE_CLOSED ? '/faults/active?include_closed=true' : '/faults/active')
}

export async function getFaultDetail(logId) {
  if (USE_MOCK) {
    return MOCK_ACTIVE_FAULTS.find((f) => f.log_id === logId) ?? null
  }
  return apiFetch(`/faults/${logId}`)
}
