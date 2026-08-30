/**
 * Shared frontend utilities.
 *
 * NOTE: this file lives under src/lib/. The repo-root .gitignore has a Python
 * `lib/` build-artifact rule that was silently ignoring this directory, so the
 * file shipped on a dev machine but never landed in the repo (the app failed to
 * resolve the import on a clean checkout). The .gitignore now re-includes
 * frontend/src/lib/ — don't reintroduce the ignore.
 */
import { clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

/** Merge Tailwind class lists, de-duplicating conflicting utilities. */
export function cn(...inputs) {
  return twMerge(clsx(inputs))
}

/**
 * Format an ISO timestamp as a compact, human-readable UTC date-time,
 * e.g. "28 Jul 2025, 06:00". Returns '—' for missing/invalid input.
 */
export function formatFaultTime(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso)
  const date = d.toLocaleDateString('en-GB', {
    day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
  })
  const time = d.toLocaleTimeString('en-GB', {
    hour: '2-digit', minute: '2-digit', timeZone: 'UTC',
  })
  return `${date}, ${time}`
}

/**
 * Build a natural-language investigation question from a fault row, used to
 * prefill the chat when a fault card is clicked, e.g.
 *   "What caused the Reheat Ineffective fault on VAV_1-1 on 28 Jul 2025?"
 */
export function faultInvestigationPrompt(fault) {
  if (!fault) return ''
  const name = fault.short_fault_name || 'fault'
  const equip = fault.equipment_name || 'the equipment'
  const day = fault.start_time
    ? new Date(fault.start_time).toLocaleDateString('en-GB', {
        day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
      })
    : null
  return day
    ? `What caused the ${name} fault on ${equip} on ${day}?`
    : `What caused the ${name} fault on ${equip}?`
}
