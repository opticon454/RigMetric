import { useQualityHostOptions, Select_QualityHost } from '../components/Select-QualityHost'
import { useSearchParams } from 'react-router-dom'
import { qs, type Tradeoff } from '../api'
import { pointKey } from '../charts'
import { LineChart, type Series } from '../charts'
import { num } from '../format'
import TagChips from '../components/TagChips'
import { Get_TradeQualityLabel } from '../components/Show-RelatedQuality'
import { useFetch } from '../hooks'
import { useLiveRefresh } from '../live'

interface Ctx { points: { series: number; engine_version: string; test: string; speculation: string | null; id: string; host_name: string; gpu_mode: string; engine: string; prompt_tokens: number; context: number; quantisation: string; concurrent_models: number | null; decode_tps: number | null; prefill_tps: number | null; request_seconds: number | null }[]; note: string }
interface Hw { rows: { context: number | null; engine_version: string; speculation: string | null; host_name: string; gpu_mode: string; engine: string; quantisation: string; runs: number; max_concurrent: number | null; decode_tps: number | null; prefill_tps: number | null; request_seconds: number | null }[] }

export default function Explore() {
  const [sp, setSp] = useSearchParams()
  const mode = sp.get('mode') ?? 'model'
  const tag = sp.get('tag') ?? ''
  const user = sp.get('user') ?? ''
  const family = sp.get('family') ?? '', quantisation = sp.get('quantisation') ?? ''
  const filters = useFetch<Record<string, string[]>>(`/api/filters${qs({ family })}`)   // the quantisations offered are the chosen model's own
  const { hosts, machine, error: hostError, reload: reloadHosts } = useQualityHostOptions(sp.get('host') ?? '')
  const tradeoff = useFetch<Tradeoff>(mode === 'tag' && tag && machine ? `/api/dashboards/tradeoff${qs({ user, host: machine.id })}` : null)
  const hostTradeoff = tradeoff.data?.host?.id === machine?.id ? tradeoff.data : undefined
  const ctx = useFetch<Ctx>(family ? `/api/dashboards/context-scaling${qs({ family, quantisation, user, include_shared: 'true' })}` : null)
  const hw = useFetch<Hw>(family ? `/api/dashboards/hardware${qs({ family, quantisation, user, include_shared: 'true' })}` : null)
  const firstRun = useFetch<{ tags: string[] } | null>(family ? `/api/runs?${qs({ family, limit: 1 })}` : null)
  const tags = firstRun.data?.tags ?? []
  useLiveRefresh(['run.finished', 'run.deleted'], () => { void ctx.reload(); void hw.reload(); void filters.reload(); void tradeoff.reload(); void reloadHosts() })
  const groups = new Map<number, Series>()
  for (const p of ctx.data?.points ?? []) {
    if (p.decode_tps === null) continue
    const shared = (p.concurrent_models ?? 0) > 1
    const suffix = shared ? ' (shared)' : ''
    const name = [p.host_name, p.gpu_mode, p.quantisation, p.engine, p.engine_version, p.context, p.test, p.speculation && `speculation ${p.speculation}`].filter(Boolean).join(' ') + suffix
    let s = groups.get(p.series)
    if (!s) { s = { name, points: [], dashed: shared }; groups.set(p.series, s) }
    s.points.push({ x: p.prompt_tokens, y: p.decode_tps })
  }
  const set = (k: string, v: string) => { const n = new URLSearchParams(sp); if (v) n.set(k, v); else n.delete(k); setSp(n, { replace: true }) }
  const setActiveTab = (m: string) => { const n = new URLSearchParams(sp); n.set('mode', m); setSp(n, { replace: true }) }
  const handleTabKeyDown = (e: React.KeyboardEvent, m: string) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setActiveTab(m) } }
  return (
    <section>
      <h1>Explore a model</h1>
      <div role="tablist" aria-label="Explore mode">
        <button role="tab" aria-selected={mode === 'model'} tabIndex={mode === 'model' ? 0 : -1} onClick={() => setActiveTab('model')} onKeyDown={e => handleTabKeyDown(e, 'model')}>By model</button>
        <button role="tab" aria-selected={mode === 'tag'} tabIndex={mode === 'tag' ? 0 : -1} onClick={() => setActiveTab('tag')} onKeyDown={e => handleTabKeyDown(e, 'tag')}>By tag</button>
      </div>
      <form className="filters" onSubmit={e => e.preventDefault()}>
        <label>User<input type="search" value={user} onChange={e => set('user', e.target.value)} placeholder="who ran the tests" /></label>
      </form>
      {mode === 'tag' && (
        <>
          <form className="filters" onSubmit={e => e.preventDefault()}>
            <Select_QualityHost hosts={hosts} machine={machine} onChange={id => set('host', id)} />
            <label>Tag<select value={tag} onChange={e => set('tag', e.target.value)}><option value="">Choose</option>{(filters.data?.tag ?? []).map(t => <option key={t}>{t}</option>)}</select></label>
          </form>
          {(hostError || tradeoff.error) && <p className="error" role="alert">{hostError || tradeoff.error}</p>}
          {tag && (
            <>
              <p className="muted">Capability tag for the models listed.</p>
              {(() => {
                const all = [...(hostTradeoff?.points ?? []), ...(hostTradeoff?.unscored ?? [])].filter(p => p.tags.includes(tag))
                if (!all.length) return <p>No models carry this tag yet.</p>
                const eligible = all.filter(p => p.rankable !== false)
                const scored = eligible.filter(p => p.quality != null)
                const sorted = [...all].sort((a, b) => (b.quality ?? -1) - (a.quality ?? -1) || b.tps - a.tps)
                const fastest = [...eligible].sort((a, b) => b.tps - a.tps)[0]
                const topQ = scored.length ? scored.reduce((a, b) => (b.quality! > a.quality!) ? b : a) : null
                return (
                  <>
                    <p className="muted">{all.length} {all.length === 1 ? 'result' : 'results'} for this tag{scored.length > 0 && <>, {scored.length} scored</>}.{fastest && <> Fastest: {fastest.family} {fastest.quantisation} at {num(fastest.tps, 0)} tokens/s</>}{topQ ? `, highest quality: ${topQ.family} ${topQ.quantisation} at quality ${num(topQ.quality!, 1)}` : ''}.</p>
                    <div className="scroll"><table><thead><tr><th>Model</th><th>Quantisation</th><th>GPU setup</th><th className="r">Tokens/s</th><th className="r">Quality</th><th className="r">Runs</th><th>Memory</th><th>Tags</th></tr></thead>
                      <tbody>{sorted.map(p => <tr key={pointKey(p)}><td><a href={`/explore?family=${encodeURIComponent(p.family)}&quantisation=${encodeURIComponent(p.quantisation)}`}>{p.family}</a></td><td>{p.quantisation}</td><td>{p.members.map(m => m.gpus).join(', ')}</td><td className="r">{num(p.tps, 0)}</td><td className="r">{p.quality != null ? num(p.quality, 1) : Get_TradeQualityLabel(p)}</td><td className="r">{p.runs}</td><td>{p.bucket ?? 'n/a'}</td><td><TagChips tags={p.tags} /></td></tr>)}</tbody></table></div>
                  </>
                )
              })()}
            </>
          )}
          {!tag && <p>Choose a tag.</p>}
        </>
      )}
      {mode === 'model' && (
        <>
          <form className="filters" onSubmit={e => e.preventDefault()}>
            <label>Model<select value={family} onChange={e => { const n = new URLSearchParams(sp); n.set('family', e.target.value); n.delete('quantisation'); setSp(n, { replace: true }) }}><option value="">Choose</option>{(filters.data?.family ?? []).map(f => <option key={f}>{f}</option>)}</select></label>
            <label>Quantisation<select value={quantisation} onChange={e => set('quantisation', e.target.value)}><option value="">All</option>{(filters.data?.quantisation ?? []).map(f => <option key={f}>{f}</option>)}</select></label>
          </form>
          {!family && <p>Choose a model to see how speed changes with prompt length and across hardware.</p>}
          {family && (
            <>
              <div className="panel"><h2>Speed against measured prompt length</h2>
              {tags.length > 0 && <TagChips tags={tags} />}
                {ctx.data?.points?.some(p => (p.concurrent_models ?? 0) > 1) && <p className="muted">Dashed lines and rows marked Shared were measured while other models ran at the same time, which is why they are slower than the solo results.</p>}
                <LineChart series={[...groups.values()].map(s => ({ ...s, points: s.points.sort((a, b) => a.x - b.x) }))} yLabel="decode tokens/s" xLabel="prompt tokens (measured, log scale)" logX />
                <p className="muted">{ctx.data?.note}</p></div>
              <div className="panel"><h2>Across hardware and GPU selection</h2>
                <div className="scroll"><table><thead><tr><th>Host</th><th>GPUs</th><th>Engine</th><th>Quant</th><th>Load</th><th className="r">Runs</th><th className="r">Decode tok/s</th><th className="r">Prefill tok/s</th><th className="r">Request s</th></tr></thead>
                  <tbody>{(hw.data?.rows ?? []).map((r, i) => <tr key={i}><td>{r.host_name}</td><td>{r.gpu_mode}</td><td>{r.engine} {r.engine_version}{r.context != null && <div>Context {num(r.context, 0)}</div>}{r.speculation && <div>Speculation {r.speculation}</div>}</td><td>{r.quantisation}</td><td>{r.max_concurrent && r.max_concurrent > 1 ? `Shared x${r.max_concurrent}` : 'Solo'}</td><td className="r">{r.runs}</td><td className="r">{num(r.decode_tps, 1)}</td><td className="r">{num(r.prefill_tps, 1)}</td><td className="r">{num(r.request_seconds, 2)}</td></tr>)}</tbody></table></div></div>
            </>
          )}
        </>
      )}
    </section>
  )
}
