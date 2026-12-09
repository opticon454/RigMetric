import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'

export interface LiveEvent { id: number; type: string; host_id: string | null; run_id: string | null; payload: Record<string, any> }
type Handler = (e: LiveEvent) => void

interface LiveState {
  connected: boolean
  paused: boolean
  setPaused: (p: boolean) => void
  pending: number
  subscribe: (h: Handler) => () => void
  resyncs: number
}

const Ctx = createContext<LiveState>({ connected: false, paused: false, setPaused: () => {}, pending: 0, subscribe: () => () => {}, resyncs: 0 })
export const useLiveState = () => useContext(Ctx)

const TYPES = ['telemetry', 'run.started', 'run.progress', 'run.finished', 'run.deleted', 'job.queued', 'job.started', 'job.progress', 'job.finished', 'job.waiting', 'job.interrupted',
  'job.missed', 'job.deleted', 'host.online', 'host.offline', 'host.outage', 'host.added', 'host.updated', 'host.update.pending', 'host.update.failed', 'host.power_cycle', 'host.power_cycle_failed', 'host.power_cycle_dry_run',
  'schedule.added']

/** One EventSource for the whole app. The browser reconnects and resends Last-Event-ID by itself, so a dropped connection catches up. */
export function LiveProvider({ children }: { children: ReactNode }) {
  const [connected, setConnected] = useState(false)
  const [paused, setPausedState] = useState(false)
  const [pending, setPending] = useState(0)
  const [resyncs, setResyncs] = useState(0)
  const handlers = useRef(new Set<Handler>())
  const pausedRef = useRef(false)
  const buffer = useRef<LiveEvent[]>([])

  const deliver = useCallback((e: LiveEvent) => handlers.current.forEach(h => h(e)), [])

  useEffect(() => {
    const es = new EventSource('/api/events')   // the sign-in cookie goes with it
    // Every (re)connection refreshes the pages once: data fetched just before the stream opened cannot have missed an event.
    es.onopen = () => { setConnected(true); setResyncs(n => n + 1) }
    es.onerror = () => setConnected(false)
    const onMessage = (m: MessageEvent) => {
      let e: LiveEvent
      try { e = JSON.parse(m.data) } catch { return }
      if (pausedRef.current) { buffer.current.push(e); setPending(buffer.current.length); return }
      deliver(e)
    }
    for (const t of TYPES) es.addEventListener(t, onMessage as EventListener)
    es.addEventListener('resync', () => setResyncs(n => n + 1))   // the server dropped events for a slow client: pages reload their data
    return () => es.close()
  }, [deliver])

  const setPaused = useCallback((p: boolean) => {
    pausedRef.current = p
    setPausedState(p)
    if (!p) { const queued = buffer.current; buffer.current = []; setPending(0); queued.forEach(deliver) }
  }, [deliver])

  const subscribe = useCallback((h: Handler) => { handlers.current.add(h); return () => { handlers.current.delete(h) } }, [])
  const value = useMemo(() => ({ connected, paused, setPaused, pending, subscribe, resyncs }), [connected, paused, setPaused, pending, subscribe, resyncs])
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

/** Call `refresh` (coalesced to at most once per 700 ms) when an event of one of `types` arrives, or after a resync. `match` can narrow by event. */
export function useLiveRefresh(types: string[], refresh: () => void, match?: (e: LiveEvent) => boolean) {
  const { subscribe, resyncs, paused } = useLiveState()
  const pausedRef = useRef(paused)
  pausedRef.current = paused
  const timer = useRef<number | undefined>(undefined)
  const latest = useRef(refresh)
  latest.current = refresh
  const key = types.join(',')
  useEffect(() => {
    const set = new Set(key.split(','))
    const fire = () => { window.clearTimeout(timer.current); timer.current = window.setTimeout(() => { if (!pausedRef.current) latest.current() }, 700) }
    const off = subscribe(e => { if (set.has(e.type) && (!match || match(e))) fire() })
    return () => { off(); window.clearTimeout(timer.current) }
  }, [subscribe, key, match])
  const first = useRef(true)
  useEffect(() => { if (first.current) { first.current = false; return } if (!paused) latest.current() }, [resyncs, paused])
}

/** The latest telemetry values per host, for live gauges. */
export function useLiveTelemetry(hostName?: string) {
  const { subscribe } = useLiveState()
  const [latest, setLatest] = useState<Record<string, number | null>>({})
  useEffect(() => subscribe(e => {
    if (e.type === 'telemetry' && (!hostName || e.payload.host === hostName)) setLatest(prev => ({ ...prev, ...e.payload.latest }))
  }), [subscribe, hostName])
  return latest
}
