import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api'

/** Fetch JSON. Keeps showing the previous data while reloading, so a live refresh never blanks the page or resets what the user is doing. */
export function useFetch<T>(path: string | null) {
  const [data, setData] = useState<T | undefined>()
  const [error, setError] = useState<string>('')
  const [loading, setLoading] = useState(true)
  const seq = useRef(0)
  const reload = useCallback(async () => {
    if (path === null) return
    const mine = ++seq.current
    try {
      const d = await api<T>(path)
      if (mine === seq.current) { setData(d); setError(''); setLoading(false) }
    } catch (e: any) {
      if (mine === seq.current) { setError(e?.message ?? String(e)); setLoading(false) }
    }
  }, [path])
  useEffect(() => { setLoading(true); void reload() }, [reload])
  return { data, error, loading, reload }
}
