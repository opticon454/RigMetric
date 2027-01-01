import MultiSelect, { split } from '../components/MultiSelect'
import { Fragment, useCallback, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, qs, type Run } from '../api'
import { num, when, Format_Cost } from '../format'
import TagChips from '../components/TagChips'
import Filters from '../components/Filters'
import { useCan } from '../auth'
import { useLiveRefresh, useLiveState } from '../live'

const FILTERS = ['kind', 'engine', 'model_family', 'family', 'quantisation', 'gpu_mode', 'host', 'status', 'tag', 'ram'] as const
const COLS: [string, string][] = [['finished_at', 'Finished'], ['kind', 'Kind'], ['test', 'Test'], ['status', 'Status'], ['host_name', 'Host'], ['engine', 'Engine'], ['model_series', 'Family'],
  ['family', 'Model'], ['quantisation', 'Quant'], ['gpu_mode', 'GPUs'], ['context', 'Context'], ['prompt_tokens', 'Prompt']]
const PAGE = 50
const NAMES: Record<string, string> = { gpu_mode: 'GPUs', ram: 'RAM', model_family: 'Family', family: 'Model', q: 'Search', prompt_min: 'Prompt at least', prompt_max: 'Prompt at most', shared: 'Load' }
const nameOf = (f: string) => NAMES[f] ?? f.charAt(0).toUpperCase() + f.slice(1)

export default function Runs() {
  const [sp, setSp] = useSearchParams()
  const [options, setOptions] = useState<Record<string, string[]>>({})
  const [rows, setRows] = useState<Run[]>([])
  const [liveThrottled, setLiveThrottled] = useState<ReadonlySet<string>>(() => new Set())
  const [total, setTotal] = useState(0)
  const [error, setError] = useState('')
  const [picked, setPicked] = useState<string[]>([])
  const canRun = useCan('operator')
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const [newer, setNewer] = useState(0)
  const requestedPage = Number(sp.get('page') ?? 0)
  const page = Number.isSafeInteger(requestedPage) && requestedPage >= 0 ? requestedPage : 0
  const pages = Math.max(1, Math.ceil(total / PAGE))
  const pageNumbers = [...new Set([0, 1, 2, page - 2, page - 1, page, page + 1, page + 2, pages - 3, pages - 2, pages - 1])].filter(p => p >= 0 && p < pages).sort((a, b) => a - b)
  const Set_Page = (p: number) => { const n = new URLSearchParams(sp); if (p) n.set('page', String(p)); else n.delete('page'); setSp(n) }
  const params: Record<string, string> = {}
  sp.forEach((v, k) => { if (k !== 'page') params[k] = v })
  const query = qs({ ...params, limit: PAGE, offset: page * PAGE })
  const exportQuery = qs(params)
  const active = Object.entries(params).filter(([k, v]) => v && k !== 'sort' && k !== 'dir')

  const load = useCallback(async () => {
    try { const d = await api<{ total: number; runs: Run[] }>(`/api/runs${query}`); setRows(d.runs); setTotal(d.total); setError(''); setNewer(0) } catch (e: any) { setError(e.message) }
  }, [query])
  useEffect(() => { void load() }, [load])
  const optionsQuery = qs(Object.fromEntries(FILTERS.filter(f => params[f]).map(f => [f, params[f]])))
  const loadOptions = useCallback(() => { api<Record<string, string[]>>(`/api/filters${optionsQuery}`).then(setOptions).catch(() => {}) }, [optionsQuery])
  useEffect(() => { loadOptions() }, [loadOptions])
  // Live: do not move rows while someone is reading. Count what arrived and offer a refresh.
  useLiveRefresh(['run.finished', 'run.started', 'run.deleted'], () => { setNewer(n => n + 1); loadOptions() })
  // Live: flag a running row as soon as its GPUs report a slowdown, without reloading the table.
  const { subscribe } = useLiveState()
  useEffect(() => subscribe(e => {
    const id = e.run_id
    if (e.type === 'telemetry' && e.payload.throttled && id) {
      setLiveThrottled(ids => ids.has(id) ? ids : new Set(ids).add(id))
    }
  }), [subscribe])

  const set = (k: string, v: string) => { const n = new URLSearchParams(sp); if (v) n.set(k, v); else n.delete(k); n.delete('page'); setSp(n, { replace: true }) }
  const sort = sp.get('sort') ?? 'finished_at', dir = sp.get('dir') ?? 'desc'
  const toggle = (id: string) => setPicked(p => p.includes(id) ? p.filter(x => x !== id) : [...p, id])
  const deletable = rows.filter(r => r.status !== 'running').map(r => r.id)
  const showCost = rows.some(r => r.gpu_mode === 'cloud')
  const allPicked = deletable.length > 0 && deletable.every(id => picked.includes(id))
  const remove = async () => {
    if (!window.confirm(`Delete ${picked.length} run${picked.length > 1 ? 's' : ''} with their samples, scores and telemetry? This cannot be undone.`)) return
    setBusy(true); setNote('')
    const results = await Promise.allSettled(picked.map(id => api(`/api/runs/${id}`, { method: 'DELETE' })))
    const failed = results.filter(r => r.status === 'rejected').length
    setNote(failed ? `${picked.length - failed} deleted, ${failed} could not be deleted.` : `${picked.length} run${picked.length > 1 ? 's' : ''} deleted.`)
    setPicked([]); setBusy(false); void load()
  }
  const exp = (f: string) => `/api/export/runs.${f}${exportQuery}`   // a normal download: the browser sends the sign-in cookie

  return (
    <section>
      <h1>Runs</h1>
      <Filters active={active.length}><form className="filters" onSubmit={e => e.preventDefault()}>
        <label>Search<input type="search" value={sp.get('q') ?? ''} onChange={e => set('q', e.target.value)} placeholder="model or quant" /></label>
        <label>User<input type="search" value={sp.get('user') ?? ''} onChange={e => set('user', e.target.value)} placeholder="who ran the tests" /></label>
        {FILTERS.map(f => {
          const opts = options[f] ?? []
          const name = nameOf(f)
          // A family with sub-families lists the parent as "(All)" and indents the children
          const show = (o: string) => {
            if (f !== 'model_family') return o
            const parent = o.split(' ')[0]
            if (!o.includes(' ')) return opts.some(x => x.startsWith(o + ' ')) ? `${o} (All)` : o
            return opts.filter(x => x.startsWith(parent + ' ')).length > 1 ? `\u00a0\u00a0${o}` : o
          }
          return <MultiSelect key={f} label={name} options={opts} value={split(sp.get(f))} show={show} onChange={v => set(f, v.join(','))} />
        })}
        <label>Prompt at least<input type="number" min={0} value={sp.get('prompt_min') ?? ''} onChange={e => set('prompt_min', e.target.value)} /></label>
        <label>Prompt at most<input type="number" min={0} value={sp.get('prompt_max') ?? ''} onChange={e => set('prompt_max', e.target.value)} /></label>
        <label>Load<select value={sp.get('shared') ?? ''} onChange={e => set('shared', e.target.value)}>
          <option value="">All</option><option value="solo">Solo</option><option value="shared">Shared</option>
        </select></label>
        <label><input type="checkbox" checked={sp.get('legacy') === 'false'} onChange={e => set('legacy', e.target.checked ? 'false' : '')} />Hide legacy results</label>
        <button type="button" onClick={() => setSp({}, { replace: true })}>Clear filters</button>
      </form></Filters>
      {active.length > 0 && <div className="chips">{active.map(([k, v]) => { const text = `${nameOf(k)}: ${v.split(',').join(', ')}`; return <button key={k} type="button" className="chip" aria-label={`Remove filter ${text}`} onClick={() => set(k, '')}>{text} ×</button> })}</div>}
      <div className={`toolbar${picked.length ? ' sticky-bar' : ''}`}>
        <span>{total.toLocaleString('en-AU')} runs</span>
        <a className="button" href={exp('csv')}>Export CSV</a>
        <a className="button" href={exp('json')}>Export JSON</a>
        {picked.length >= 2 && picked.length <= 10 && <Link className="button primary" to={`/compare?ids=${picked.join(',')}`}>Compare {picked.length}</Link>}
        {picked.length > 10 && <span className="muted">Compare takes up to 10 runs</span>}
        {canRun && picked.length > 0 && <button type="button" className="danger" disabled={busy} onClick={() => void remove()}>Delete {picked.length}</button>}
        {note && <span role="status">{note}</span>}
        {newer > 0 && <button type="button" className="notice" onClick={() => void load()}>{newer} update{newer > 1 ? 's' : ''} available: show</button>}
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="scroll">
        <table className="stack">
          <thead><tr><th><input type="checkbox" aria-label="Select all runs on this page" checked={allPicked} onChange={() => setPicked(p => allPicked ? p.filter(id => !deletable.includes(id)) : [...new Set([...p, ...deletable])])} /></th>
            <th>ID</th>
            {COLS.map(([k, t]) => <th key={k} title={k === 'context' ? 'Configured context limit in tokens. Prompt is the measured input length.' : undefined} aria-sort={sort === k ? (dir === 'asc' ? 'ascending' : 'descending') : 'none'}><button type="button" className="th" onClick={() => { const n = new URLSearchParams(sp); n.set('sort', k); n.set('dir', sort === k && dir === 'desc' ? 'asc' : 'desc'); setSp(n, { replace: true }) }}>{t}{sort === k ? (dir === 'asc' ? ' ▲' : ' ▼') : ''}</button></th>)}
            <th className="r">Decode tok/s</th><th className="r">Prefill tok/s</th><th className="r">Request s</th>{showCost && <th className="r">Cost (US$)</th>}</tr></thead>
          <tbody>
            {rows.map(r => (
              <tr key={r.id} className={r.status === 'running' ? 'running' : ''}>
                <td className="pick"><input type="checkbox" aria-label={`Select ${r.family || r.model || 'Unnamed model'}${r.quantisation ? ` ${r.quantisation}` : ''}`} checked={picked.includes(r.id)} onChange={() => toggle(r.id)} /></td>
                <td className="opt"><code title={r.id}>{r.id.slice(0, 8)}</code></td>
                <td data-label="Finished"><Link to={`/runs/${r.id}`}>{when(r.finished_at ?? r.started_at)}</Link></td><td data-label="Kind">{r.kind}</td><td data-label="Test">{r.test}{r.size != null && <div className="muted">{r.size} {r.kind === 'quality' ? 'questions' : 'requests'}</div>}{r.score != null && <div>{num(r.score, 1)}%</div>}</td><td data-label="Status"><span className={`status ${r.status}`}>{r.status}</span>{r.exclusion_reason && <div>Excluded: {r.exclusion_reason}</div>}{r.note && <div>Note: {r.note}</div>}{r.legacy && <> <span className="status">Legacy</span></>}{(r.throttled || liveThrottled.has(r.id)) && <> <span className="status throttled">throttled</span></>}</td>
                <td data-label="Host">{r.host_name}</td><td data-label="Engine">{r.engine}</td><td className="opt">{r.model_series ?? r.model_family ?? ''}</td><td className="wide lead">{r.family || r.model || 'Unnamed model'}{r.concurrent_models && r.concurrent_models > 1 && <span className="badge" title={`Measured while ${r.concurrent_models} models ran at once`}>shared x{r.concurrent_models}</span>}<TagChips tags={r.tags} /></td><td data-label="Quant">{r.quantisation}</td><td data-label="GPUs">{r.gpu_mode}</td><td className="r" data-label="Context">{r.context ? num(r.context, 0) : 'Not recorded'}</td><td data-label="Prompt">{r.prompt_tokens ?? ''}</td>
                <td className="r" data-label="Decode tok/s">{num(r.summary?.medians?.decode_tokens_per_second, 1)}</td><td className="r" data-label="Prefill tok/s">{num(r.summary?.medians?.prefill_tokens_per_second, 1)}</td><td className="r" data-label="Request s">{num(r.summary?.medians?.request_seconds, 2)}</td>{showCost && <td className="r" data-label="Cost (US$)">{Format_Cost(r)}</td>}
              </tr>
            ))}
            {rows.length === 0 && <tr><td colSpan={COLS.length + 5 + (showCost ? 1 : 0)}>No runs match.</td></tr>}
          </tbody>
        </table>
      </div>
      <nav className="toolbar pagination" aria-label="Run pages">
        <button type="button" disabled={page === 0} onClick={() => Set_Page(page - 1)}>Previous</button>
        {pageNumbers.map((p, i) => <Fragment key={p}>
          {i > 0 && p > pageNumbers[i - 1] + 1 && <span aria-hidden="true">…</span>}
          <button type="button" aria-label={`Page ${p + 1}`} aria-current={p === page ? 'page' : undefined} onClick={() => Set_Page(p)}>{p + 1}</button>
        </Fragment>)}
        <button type="button" disabled={page + 1 >= pages} onClick={() => Set_Page(page + 1)}>Next</button>
        <span>of {pages}</span>
        <form className="page-jump" onSubmit={e => { e.preventDefault(); const target = Number(new FormData(e.currentTarget).get('page')); if (Number.isSafeInteger(target) && target >= 1 && target <= pages) Set_Page(target - 1) }}>
          <label>Go to page<input key={page} type="number" name="page" min={1} max={pages} step={1} required defaultValue={page + 1} /></label>
          <button type="submit">Go</button>
        </form>
      </nav>
    </section>
  )
}
