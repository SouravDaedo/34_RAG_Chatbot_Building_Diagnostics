import { useState, useEffect, useCallback } from 'react'
import { getActiveFaults } from '../api/faults.js'

const POLL_INTERVAL_MS = 300_000  // refresh active faults every 5 min

export function useFaults() {
  const [faults, setFaults] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [lastRefresh, setLastRefresh] = useState(null)

  const refresh = useCallback(async () => {
    try {
      setError(null)
      const data = await getActiveFaults()
      setFaults(data)
      setLastRefresh(new Date())
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }, [])

  // Initial load
  useEffect(() => { refresh() }, [refresh])

  // Periodic poll to keep fault list fresh
  useEffect(() => {
    const id = setInterval(refresh, POLL_INTERVAL_MS)
    return () => clearInterval(id)
  }, [refresh])

  return { faults, loading, error, refresh, lastRefresh }
}
