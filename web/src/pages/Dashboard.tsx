import { useQualityHostOptions, Select_QualityHost } from '../components/Select-QualityHost'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { qs, type Tradeoff } from '../api'
import { pointKey } from '../charts'
import { num } from '../format'
import { useFetch } from '../hooks'
import { useLiveRefresh } from '../live'
import TagChips from '../components/TagChips'
import { TradeChart } from '../components/TradeChart'

const BUCKETS = ['<=8 GB', '9-16 GB', '17-24 GB', '25-32 GB', '33-64 GB', '65-128 GB', '>128 GB']

function Chip({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return <button type="button" className={`chip ${active ? 'active' : ''}`} aria-pressed={active} onClick={onClick}>{children}</button>
}

export default function Dashboard() {
  const [sp, setSp] = useSearchParams()
  const bucket = sp.get('bucket') ?? '', since = sp.get('since_days') ?? '', host = sp.get('host') ?? ''
  const { hosts, machine, error: hostError, reload: reloadHosts } = useQualityHostOptions(host)
  const path = machine ? `/api/dashboards/tradeoff${qs({ bucket, since_days: since, host: machine.id })}` : null
  const { data: tradeoff, error, loading, reload } = useFetch<Tradeoff>(path)
  const data = tradeoff?.host?.id === machine?.id ? tradeoff : undefined
  const known = useRef<Set<string>>(new Set())
  const [fresh, setFresh] = useState<Set<string>>(new Set())
  const [updated, setUpdated] = useState<Date | null>(null)
  useLiveRefresh(['run.finished', 'host.updated'], () => { void reload(); void reloadHosts() })

  const keys = useMemo(() => new Set((data?.points ?? []).map(pointKey)), [data])
  useEffect(() => {
    if (!data) return
    if (known.current.size > 0) setFresh(new Set([...keys].filter(k => !known.current.has(k))))
    known.current = keys
    setUpdated(new Date())
  }, [keys, data])

  const set = (k: string, v: string) => { const n = new URLSearchParams(sp); if (v) n.set(k, v); else n.delete(k); setSp(n, { replace: true }) }

  return (
    <section>
      <h1>Quality against speed</h1>
      <p className="muted">Measure every model, engine, and GPU rig.</p>
      <div className="filters"><Select_QualityHost hosts={hosts} machine={machine} onChange={id => set('host', id)} /></div>
      <div className="chips" role="group" aria-label="Memory size">
        {BUCKETS.map(b => <Chip key={b} active={bucket.split(',').includes(b)} onClick={() => set('bucket', bucket.split(',').includes(b) ? '' : b)}>{b}</Chip>)}
        <Chip active={!bucket} onClick={() => set('bucket', '')}>All</Chip>
        <span className="sep" />
        <div role="group" aria-label="Time range" className="chips">
          <Chip active={!since} onClick={() => set('since_days', '')}>All time</Chip>
          <Chip active={since === '30'} onClick={() => set('since_days', '30')}>Last 30 days</Chip>
        </div>
      </div>
      {(error || hostError) && <p className="error" role="alert">{error || hostError}</p>}
      <TradeChart data={data ?? null} newKeys={known.current.size > 0 ? fresh : undefined} loading={loading && hosts?.length !== 0} />
      {data && (
        <>
          <div className="cards">
            {data.cards.map((c, i) => (
              <div className="card" key={c.title}>
                <div className="card-title"><span className="num-badge">{i + 1}</span> {c.title}</div>
                <div className="card-name">{c.point.family} {c.point.quantisation}<TagChips tags={c.point.tags} /></div>
                <div>{c.point.members.map(m => m.gpus).join(', ')}</div>
                <div>{num(c.point.tps, 0)} tokens/s, quality {num(c.point.quality, 1)}, {c.point.runs} runs</div>
              </div>
            ))}
          </div>
          {updated && <p className="muted">Updated {updated.toLocaleTimeString('en-AU')}.</p>}
        </>
      )}
    </section>
  )
}
