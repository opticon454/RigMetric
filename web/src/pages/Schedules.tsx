import MultiSelect from '../components/MultiSelect'
import { Fragment, useEffect, useState } from 'react'
import { api, type Job, type CloudEstimate } from '../api'
import { useCan, useMe } from '../auth'
import { when, num, Format_Estimate } from '../format'
import { useFetch } from '../hooks'
import { useLiveRefresh } from '../live'

interface Sched { id: string; host: string; plan: string; kind: string; cron: string | null; tz: string; run_at: string | null; next_run_at: string | null; last_run_at: string | null; enabled: boolean; misfire: string }

export default function Schedules() {
  const canRun = useCan('operator')
  const sch = useFetch<Sched[]>('/api/schedules')
  useLiveRefresh(['schedule.added', 'job.queued', 'job.started', 'job.finished', 'job.deleted', 'job.missed', 'job.waiting', 'job.interrupted'], () => { void sch.reload() })
  const act = async (fn: () => Promise<unknown>) => { await fn(); void sch.reload() }
  return (
    <section>
      <h1>Schedules and queue</h1>
      <div className="panel"><h2>Schedules</h2>
        <div className="scroll"><table className="stack"><thead><tr><th>Plan</th><th>Host</th><th>When</th><th>Next run</th><th>Last run</th><th>If missed</th><th>Enabled</th><th /></tr></thead>
          <tbody>{(sch.data ?? []).map(s => (
            <tr key={s.id}><td className="wide lead">{s.plan}</td><td data-label="Host">{s.host}</td><td data-label="When">{s.kind === 'cron' ? `${s.cron} (${s.tz})` : `once, ${when(s.run_at)}`}</td><td data-label="Next run">{when(s.next_run_at)}</td><td data-label="Last run">{when(s.last_run_at)}</td><td data-label="If missed">{s.misfire === 'skip' ? 'skip' : 'run late'}</td>
              <td data-label="Enabled">{canRun ? <EnableBox s={s} onDone={() => void sch.reload()} /> : (s.enabled ? 'yes' : 'no')}</td>
              <td>{canRun && <button type="button" onClick={() => act(() => api(`/api/schedules/${s.id}`, { method: 'DELETE' }))}>Delete</button>}</td></tr>))}
            {(sch.data ?? []).length === 0 && <tr><td colSpan={8}>No schedules yet. Create one from Run tests.</td></tr>}</tbody></table></div></div>
      <details className="panel recent-jobs" open><summary><h2>Recent jobs</h2></summary><JobTable /></details>
    </section>
  )
}

function EnableBox({ s, onDone }: { s: Sched; onDone: () => void }) {
  const [on, setOn] = useState(s.enabled)
  useEffect(() => setOn(s.enabled), [s.enabled])
  return <input type="checkbox" aria-label={`Enable schedule for ${s.plan}`} checked={on} onChange={async e => {
    const want = e.target.checked
    setOn(want)
    try { await api(`/api/schedules/${s.id}`, { method: 'PATCH', json: { enabled: want } }) } catch { setOn(!want) }
    onDone()
  }} />
}

// Where each step of a job stands, worked out from the job's status and the index of the step it is on (earlier steps finished, later ones have not started).
type JobFilters = Record<string, string | string[]>   // a list for the pick filters (tick several), text for the others
function filterBox(f: (typeof JOB_FILTERS)[number], options: Record<string, string[] | null>, flt: JobFilters, set: (x: JobFilters) => void) {
  const on = (v: string | string[]) => set({ ...flt, [f.key]: v })
  if (f.pick) return <MultiSelect label="" ariaLabel={`Filter jobs by ${f.label}`} options={options[f.key] ?? []} value={Array.isArray(flt[f.key]) ? flt[f.key] as string[] : []} onChange={on} />
  return <input type="search" aria-label={`Filter jobs by ${f.label}`} placeholder="Filter" value={typeof flt[f.key] === 'string' ? flt[f.key] as string : ''} onChange={e => on(e.target.value)} />
}

export function stepStates(j: Job): { label: string; cls: string }[] {
  const at = Math.min(Math.max(j.progress?.step_index ?? 0, 0), Math.max((j.steps?.length ?? 1) - 1, 0))
  return (j.steps ?? []).map((_, i) => {
    if (j.status === 'done') return { label: 'completed', cls: 'done' }
    if (j.status === 'queued') return { label: 'queued', cls: 'queued' }
    if (i < at) return { label: 'completed', cls: 'done' }
    if (i === at) return j.status === 'running' || j.status === 'starting' ? { label: 'in progress', cls: 'running' } : j.status === 'failed' ? { label: 'failed', cls: 'failed' } : { label: j.status, cls: j.status }
    return j.status === 'running' || j.status === 'starting' ? { label: 'queued', cls: 'queued' } : { label: 'not run', cls: 'skipped' }
  })
}

const JOB_FILTERS = [
  { key: 'queued', label: 'Queued', pick: false }, { key: 'by', label: 'By', pick: true },
  { key: 'host', label: 'Host', pick: true }, { key: 'plan', label: 'Plan', pick: true },
  { key: 'engine', label: 'Engine', pick: false }, { key: 'model', label: 'Model', pick: false },
  { key: 'gpus', label: 'GPUs', pick: false }, { key: 'context', label: 'Context', pick: false }, { key: 'status', label: 'Status', pick: true },
  { key: 'why', label: 'Why', pick: false },
]

export function JobTable() {
  const canRun = useCan('operator')
  const hideBy = !useMe()?.multi_user
  const [flt, Set_Filters] = useState<JobFilters>({})
  const [page, Set_Page] = useState(0)
  const [sort, setSort] = useState<{ key: string; dir: 1 | -1 } | null>(null)
  const query = new URLSearchParams({ paged: 'true', limit: '50', offset: String(page * 50), filters: JSON.stringify(flt), tz: Intl.DateTimeFormat().resolvedOptions().timeZone })
  if (sort) { query.set('sort', sort.key); query.set('dir', sort.dir === 1 ? 'asc' : 'desc') }
  const result = useFetch<{ jobs: Job[]; total: number; options: Record<string, string[] | null> }>(`/api/jobs?${query}`)
  const jobs = result.data?.jobs ?? []
  const total = result.data?.total ?? 0
  const pages = Math.max(1, Math.ceil(total / 50))
  const options = result.data?.options ?? {}
  const onChange = () => { void result.reload() }
  useLiveRefresh(['job.queued', 'job.started', 'job.finished', 'job.deleted', 'job.missed', 'job.waiting', 'job.interrupted', 'job.progress'], onChange)
  useEffect(() => { if (!result.loading && page >= pages) Set_Page(pages - 1) }, [page, pages, result.loading])
  const setFlt = (value: JobFilters) => { Set_Filters(value); Set_Page(0) }
  const cycle = (key: string) => { Set_Page(0); setSort(s => !s || s.key !== key ? { key, dir: 1 } : s.dir === 1 ? { key, dir: -1 } : null) }
  const head = (key: string, label: string) => <button type="button" className="sort" onClick={() => cycle(key)} aria-label={`Sort by ${label}`}>{label}{sort?.key === key ? (sort.dir === 1 ? ' ▲' : ' ▼') : ''}</button>
  const pageNumbers = Array.from({ length: pages }, (_, p) => p).filter(p => p < 3 || p >= pages - 3 || Math.abs(p - page) <= 2)
  const [busy, setBusy] = useState<string | null>(null)
  const [message, setMessage] = useState('')
  const [open, setOpen] = useState<Set<string>>(new Set())
  const [sel, setSel] = useState<string[]>([])
  const finished = (j: Job) => !['queued', 'running', 'starting'].includes(j.status)
  const ids = jobs.map(j => j.id)
  const allSel = ids.length > 0 && ids.every(id => sel.includes(id))
  const chosen = jobs.filter(j => sel.includes(j.id))
  const active = chosen.filter(j => !finished(j)), done = chosen.filter(finished)
  const bulk = async (action: 'cancel' | 'rerun' | 'delete', list: Job[]) => {
    if (list.length === 0) return
    const n = list.length, s = n > 1 ? 's' : ''
    if (action === 'delete' && !window.confirm(`Delete ${n} job${s} from the list? Their runs and results are kept.`)) return
    let confirmed = false
    if (action === 'rerun') {
      try {
        const estimates = await Promise.all(list.map(j => api<CloudEstimate>(`/api/jobs/${j.id}/estimate`)))
        const paid = estimates.filter(e => e.cloud)
        if (paid.length) {
          if (!window.confirm(`Queue ${paid.length} paid cloud job(s)? Estimated cost ranges: ${paid.map(Format_Estimate).join('; ')}. Estimates are not spend limits.`)) return
          confirmed = true
        }
      } catch (e: any) { setMessage(e.message); return }
    }
    setBusy('bulk'); setMessage('')
    const results = await Promise.allSettled(list.map(j => api(`/api/jobs/${j.id}${action === 'delete' ? '' : '/' + action}`, { method: action === 'delete' ? 'DELETE' : 'POST', ...(action === 'rerun' ? { json: { cloud_confirmed: confirmed } } : {}) })))
    const failed = results.filter(r => r.status === 'rejected').length
    const did = action === 'cancel' ? 'stop requested for' : action === 'delete' ? 'deleted' : 'queued again:'
    setMessage(failed ? `${n - failed} of ${n} job${s}: ${did} the rest failed.` : `${n} job${s} ${did === 'deleted' ? 'deleted. Their runs and results are kept.' : did === 'queued again:' ? 'queued again.' : 'asked to stop.'}`)
    setSel([]); setBusy(null); onChange()
  }
  const pick = (id: string) => setSel(x => x.includes(id) ? x.filter(i => i !== id) : [...x, id])
  const toggle = (id: string) => setOpen(o => { const n = new Set(o); if (n.has(id)) n.delete(id); else n.add(id); return n })
  return (<>
    {result.error && <p role="alert">{result.error}</p>}
    <p role="status">{total.toLocaleString('en-AU')} jobs{total > 0 ? `, showing ${(page * 50 + 1).toLocaleString('en-AU')}–${Math.min(page * 50 + jobs.length, total).toLocaleString('en-AU')}` : ''}{result.loading ? ' (loading)' : ''}</p>
    {message && <p role="status">{message}</p>}
    {canRun && <p className="job-actions" role="toolbar" aria-label="Actions for the selected jobs"><span>{chosen.length} selected</span> <button type="button" disabled={busy === 'bulk' || active.length === 0} onClick={() => void bulk('cancel', active)}>Stop or cancel{active.length ? ` (${active.length})` : ''}</button> <button type="button" disabled={busy === 'bulk' || done.length === 0} onClick={() => void bulk('rerun', done)}>Run again{done.length ? ` (${done.length})` : ''}</button> <button type="button" className="danger" disabled={busy === 'bulk' || done.length === 0} onClick={() => void bulk('delete', done)}>Delete{done.length ? ` (${done.length})` : ''}</button> {(Object.values(flt).some(v => v.length > 0) || sort) && <button type="button" onClick={() => { setFlt({}); setSort(null) }}>Clear filters and sorting</button>} <span className="hint">Click rows to select them.</span></p>}
    <div className="scroll"><table className="job-table stack keep-head fold"><thead><tr><th className="pick">{canRun && ids.length > 0 && <label className="inline"><input type="checkbox" aria-label="Select all jobs shown" disabled={result.loading} checked={allSel} onChange={() => setSel(allSel ? [] : ids)} /><span className="sr">Select all</span></label>}</th><th className="opt">Job ID</th>{[...JOB_FILTERS.slice(0, 9).map(f => <th key={f.key} className={f.key === 'by' && hideBy ? 'hidden-col' : undefined} aria-sort={sort?.key === f.key ? (sort.dir === 1 ? 'ascending' : 'descending') : undefined}>{head(f.key, f.label)}{filterBox(f, options, flt, setFlt)}</th>), <th key="p" aria-sort={sort?.key === 'progress' ? (sort.dir === 1 ? 'ascending' : 'descending') : undefined}>{head('progress', 'Progress')}</th>, <th key="w" aria-sort={sort?.key === 'why' ? (sort.dir === 1 ? 'ascending' : 'descending') : undefined}>{head('why', 'Why')}{filterBox(JOB_FILTERS[9], options, flt, setFlt)}</th>]}</tr></thead>
      <tbody>{jobs.map(j => (
        <tr key={j.id} className={sel.includes(j.id) ? 'selected' : undefined} onClick={canRun && !result.loading ? e => { if (!(e.target as HTMLElement).closest('button, input, select, a')) pick(j.id) } : undefined}   /* the rows are the old page until the new one arrives */><td className="pick">{canRun && <input type="checkbox" aria-label={`Select job from ${when(j.queued_at)}`} disabled={result.loading} checked={sel.includes(j.id)} onChange={() => pick(j.id)} />}</td><td data-label="Job ID"><code title={j.id}>{j.id.slice(0, 8)}</code></td><td data-label="Queued">{when(j.queued_at)}</td><td data-label="By" className={hideBy ? 'hidden-col' : undefined}>{j.user_name ?? ''}</td><td data-label="Host">{j.host}</td><td data-label="Plan">{j.plan ?? j.trigger}</td><td data-label="Engine">{[...new Set((j.engines ?? '').split(', ').map(engine => engine.replace(/^(llama\.cpp|Momoe|Strata|PolyStrata) - .+$/, '$1')))].join(', ')}</td><td data-label="Model">{j.models || ''}</td><td data-label="GPUs">{(j.steps?.some(s => s.params?._cloud) ? 'Cloud' : j.gpus) || <span className="muted" title="No GPUs were chosen, so the engine used its usual GPUs">Default</span>}</td><td data-label="Context" title="Configured context limit in tokens. Multiple values mean the job uses several limits.">{j.contexts?.length ? j.contexts.map(v => num(v, 0)).join('; ') : 'Not recorded'}</td><td data-label="Status"><span className={`status ${j.status}`}>{j.status}</span></td>
          <td className="wide lead" data-label="Progress"><div className="job-progress">{j.status === 'running' && j.progress?.steps ? <progress max={j.progress.steps} value={(j.progress.step_index ?? 0)} aria-label="Job progress" /> : ''} {j.steps?.length > 0 && <button type="button" className="info" aria-expanded={open.has(j.id)} aria-label={`${open.has(j.id) ? 'Hide' : 'Show'} the tests in this job`} onClick={() => toggle(j.id)}>{open.has(j.id) ? '▲' : '…'}</button>}</div>{(j.progress?.step || (j.status === 'running' && j.progress?.detail)) && <div className="job-step">{j.progress?.step ?? ''}{j.status === 'running' && j.progress?.detail && <span className="job-detail">{j.progress.detail}</span>}</div>}
            {open.has(j.id) && <ol className="job-steps" aria-label="Tests in this job">{stepStates(j).map((st, i) => <li key={i}><span>{j.steps[i]?.test}</span><span className={`status ${st.cls}`}>{st.label}</span></li>)}</ol>}</td><td className="wide" data-label="Why">{j.reason}</td></tr>))}
        {jobs.length === 0 && <tr><td colSpan={13}>{Object.values(flt).some(v => v.length) ? 'No jobs match the filters.' : 'No jobs.'}</td></tr>}</tbody></table></div>
    <nav className="toolbar pagination" aria-label="Job pages">
      <button type="button" disabled={page === 0 || result.loading} onClick={() => Set_Page(page - 1)}>Previous</button>
      {pageNumbers.map((p, i) => <Fragment key={p}>
        {i > 0 && p > pageNumbers[i - 1] + 1 && <span aria-hidden="true">…</span>}
        <button type="button" aria-label={`Page ${p + 1}`} aria-current={p === page ? 'page' : undefined} onClick={() => Set_Page(p)}>{p + 1}</button>
      </Fragment>)}
      <button type="button" disabled={page + 1 >= pages || result.loading} onClick={() => Set_Page(page + 1)}>Next</button>
      <span>of {pages}</span>
      <form className="page-jump" onSubmit={e => { e.preventDefault(); const target = Number(new FormData(e.currentTarget).get('page')); if (Number.isSafeInteger(target) && target >= 1 && target <= pages) Set_Page(target - 1) }}>
        <label>Go to page<input key={page} type="number" name="page" min={1} max={pages} step={1} required defaultValue={page + 1} /></label>
        <button type="submit">Go</button>
      </form>
    </nav></>
  )
}
