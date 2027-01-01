import { useQualityHostOptions } from '../components/Select-QualityHost'
import MultiSelect, { split } from '../components/MultiSelect'
import { useCallback, useEffect, useMemo, useRef } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { type Thinking, QUALITY_SETS, type Point, type Tradeoff, type QualityHost, qs } from '../api'
import { num, Format_Cost } from '../format'
import { useFetch } from '../hooks'
import { useLiveRefresh } from '../live'
import { TradeChart } from '../components/TradeChart'
import TagChips from '../components/TagChips'
import { pointKey } from '../charts'

interface Win { host?: string; family: string; quantisation: string; wins: number; quality_wins: number; speed_wins: number; tags_won: string[]; score?: number; tags_scored?: number; suits_all?: boolean }
interface Overall { contests: number; leaders: Win[]; tied: boolean; tags?: number }
interface Rec { tag: string; recommended?: (Point & { balanced?: number }) | null; best_quality: Point | null; fastest: Point | null; scored: number; unscored: number }
interface ReferenceProfile {
  machine?: string
  run_id: string; source_path: string; model: string | null; label: string | null; engine: string | null
  score: number; correct: number; total: number; is_best: boolean; comparison_key: string
  hardware: Record<string, unknown>; settings: Record<string, unknown>; provenance: Record<string, unknown>; extra: Record<string, unknown>
}
interface ReferenceTask {
  suite: string; task_id: string; label: string; metric: string; informational: boolean; profiles: ReferenceProfile[]
}
interface GpuLeader { gpu_mode: string; contests: number; leader: Win | null; models: number }
interface Lean { host?: string; family: string; quantisation: string; point: Point }
interface Recs { machines: Pick<QualityHost, 'id' | 'name'>[]; thinking: Thinking; results: Rec[]; overall?: Overall; leaders?: { quality: Lean | null; speed: Lean | null }; leader_rules?: { readable_tps: number; quality_margin: number }; sets_total?: number; gpu: string; ram: string; ram_options: string[]; gpu_leaders: GpuLeader[]; shared_excluded: number; reference_tasks: ReferenceTask[] }

// The agent records a setup as its card names joined by " + ". Tests count as run on the ticked GPUs only when a setup uses exactly those cards.
const gpuNames = (mode: string) => mode.split(' + ').map(n => n.trim()).filter(Boolean)
// Runs spell one card several ways ('3060', 'RTX 3060', 'NVIDIA GeForce RTX 3060'), so cards are compared without vendor and series words.
const gpuKey = (n: string) => n.toLowerCase().replace(/\b(nvidia|geforce|quadro|rtx|gtx|amd|radeon)\b/g, '').replace(/\s+/g, ' ').trim()
const setKey = (names: string[]) => [...new Set(names.map(gpuKey))].sort().join('|')

const runsLink = (m: { family: string; quantisation: string; host?: string }) => `/runs${qs({ family: m.family, quantisation: m.quantisation, host: m.host })}`
const modelName = (m: { family: string; quantisation: string; host?: string }) => `${m.family} ${m.quantisation}${m.host ? ` on ${m.host}` : ''}`
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

/** What a leader's numbers rest on, so a thin result is not read as a settled one. */
function Caveats({ p, total }: { p: Point; total?: number }) {
  const setups = p.setups ?? []
  const notes = [
    p.runs < 3 && `Speed rests on ${plural(p.runs, 'run')}.`,
    setups.length > 1 && `This point groups similar results from ${setups.length} GPU setups.`,
    total && p.quality_sets !== undefined && p.quality_sets < total && `Scored on ${p.quality_sets} of ${total} quality sets, so it is not directly comparable with models scored on more.`,
    (p.quality_runs ?? 0) < 3 && `Quality rests on ${plural(p.quality_runs ?? 0, 'run')} per set; a difference of a few points is within the noise.`,
  ].filter(Boolean) as string[]
  return notes.length ? <ul className="muted">{notes.map(n => <li key={n}>{n}</li>)}</ul> : <p className="muted">Several runs back this result.</p>
}

const FILTER_KEYS = ['gpus', 'ram', 'user', 'host', 'model_family', 'family', 'quantisation']   // the view and shared-load switches are settings, not filters

export default function Recommendations() {
  const [searchParams, setSearchParams] = useSearchParams()
  const includeShared = searchParams.get('include_shared') === 'true'
  const setIncludeShared = useCallback((val: boolean) => {
    const next = new URLSearchParams(searchParams)
    if (val) next.set('include_shared', 'true')
    else next.delete('include_shared')
    setSearchParams(next)
  }, [searchParams, setSearchParams])
  const gpus = split(searchParams.get('gpus'))
  const setGpus = (v: string[]) => { const next = new URLSearchParams(searchParams); if (v.length) next.set('gpus', v.join(',')); else next.delete('gpus'); setSearchParams(next) }
  const { data: gpuFilter, reload: reloadGpus } = useFetch<Record<string, string[]>>('/api/filters')
  useLiveRefresh(['run.finished'], () => { void reloadGpus() })
  const gpuModes = (gpuFilter?.gpu_mode ?? []).filter(m => m.toLowerCase() !== 'cloud')
  const gpuOptions = useMemo(() => {
    const seen = new Map<string, string>()   // one entry per card, named by its fullest spelling
    for (const m of (gpuFilter?.gpu_mode ?? []).filter(m => m.toLowerCase() !== 'cloud')) for (const n of gpuNames(m)) { const k = gpuKey(n); if (n.length > (seen.get(k)?.length ?? 0)) seen.set(k, n) }
    return [...seen.values()].sort((a, b) => a.localeCompare(b))
  }, [gpuFilter])
  const gpu = gpus.length ? gpuModes.filter(m => setKey(gpuNames(m)) === setKey(gpus)).join(',') : ''   // the setups the server filters on
  const gpuWaiting = gpus.length > 0 && !gpuFilter, gpuNone = gpus.length > 0 && !!gpuFilter && !gpu
  const ram = searchParams.get('ram') ?? ''
  const user = searchParams.get('user') ?? ''
  const setUser = (v: string) => { const next = new URLSearchParams(searchParams); if (v) next.set('user', v); else next.delete('user'); setSearchParams(next, { replace: true }) }
  const setRam = (v: string[]) => { const next = new URLSearchParams(searchParams); if (v.length) next.set('ram', v.join(',')); else next.delete('ram'); setSearchParams(next) }
  const { hosts, error: hostError, reload: reloadHosts } = useQualityHostOptions()
  const picked = split(searchParams.get('host')).map(v => hosts?.find(h => h.id === v || h.name === v)?.name ?? v)   // none ticked is all machines
  const selection = picked.join(',') || 'all'
  const ready = !!hosts?.length
  const isSelected = (m?: { name: string }[]) => !!m && (!picked.length || (m.length === picked.length && m.every(h => picked.includes(h.name))))
  useLiveRefresh(['run.finished'], () => { void reloadHosts() })
  const pickModel = searchParams.get('family') ?? '', pickQuant = searchParams.get('quantisation') ?? ''
  const pickType = searchParams.get('model_family') ?? ''
  const setParam = (k: string, v: string[]) => { const next = new URLSearchParams(searchParams); if (v.length) next.set(k, v.join(',')); else next.delete(k); setSearchParams(next) }
  const thinking = searchParams.get('thinking') === 'on' ? 'on' : 'off'
  const filters = { include_shared: includeShared ? 'true' : '', gpu_mode: gpu, ram, user, quantisation: pickQuant, model_family: pickType }
  const qualityParams = { ...filters, hosts: selection, thinking }
  const tradeoffUrl = !ready || gpuWaiting || gpuNone ? null : `/api/dashboards/tradeoff${qs({ ...qualityParams, family: pickModel })}`
  const runFilters = { host: picked.join(','), family: pickModel, quantisation: pickQuant, model_family: pickType }
  const { data: options } = useFetch<Record<string, string[]>>(ready ? `/api/filters${qs(runFilters)}` : null)
  const costView = searchParams.get('view') === 'cost'
  const costRuns = useFetch<Array<{ id: string; family: string; model: string; gpu_mode: string; summary: Record<string, any>; quality: number | null; status: string }>>(costView && ready ? `/api/dashboards/cloud-cost${qs({ ...filters, ...runFilters })}` : null)
  useLiveRefresh(['run.finished', 'cloud.usage'], () => { void costRuns.reload() })
  const { data: archive } = useFetch<ReferenceTask[]>(`/api/dashboards/reference-archive${qs({ quantisation: pickQuant, model_family: pickType })}`)
  const recommendationsUrl = !ready || gpuWaiting || gpuNone ? null : `/api/dashboards/recommendations${qs(qualityParams)}`
  const { data: recommendations, error, reload } = useFetch<Recs>(recommendationsUrl)
  const data = isSelected(recommendations?.machines) && recommendations?.thinking === thinking && recommendations?.gpu === gpu ? recommendations : undefined
  useLiveRefresh(['run.finished'], () => { void reload() })
  const { data: tradeoffData, error: tradeoffError, loading: tradeoffLoading, reload: reloadTradeoff } = useFetch<Tradeoff>(tradeoffUrl)
  const tradeoff = isSelected(tradeoffData?.machines) && tradeoffData?.thinking === thinking ? tradeoffData : undefined
  const methods = Object.entries(tradeoff?.methods ?? {})
  useLiveRefresh(['run.finished'], () => { void reloadTradeoff() })
  const known = useRef<Set<string>>(new Set())
  const keys = useMemo(() => new Set((tradeoff?.points ?? []).map(pointKey)), [tradeoff])
  useEffect(() => {
    if (!tradeoff) return
    known.current = keys
  }, [keys, tradeoff])
  const referenceTasks = data?.reference_tasks.map(task => task.profiles.length ? task : archive?.find(a => a.suite === task.suite && a.task_id === task.task_id) ?? task) ?? archive
  const filterForm = (
    <>
      {(
        <form className="filters" aria-label="Filters" onSubmit={e => e.preventDefault()}>
          <MultiSelect label="GPUs" options={gpuOptions} value={gpus} onChange={setGpus} />
          {((data?.ram_options.length ?? 0) > 1 || ram) && <MultiSelect label="RAM" options={data?.ram_options ?? []} value={split(ram)} onChange={setRam} />}
          <label className="user-filter">User<input type="search" value={user} onChange={e => setUser(e.target.value)} placeholder="who ran the tests" /></label>
        <MultiSelect label="Machine" all="All Machines" options={(hosts ?? []).map(h => h.name)} value={picked} onChange={v => setParam('host', v)} />
        <MultiSelect label="Family" options={(options?.model_family ?? []).filter(v => !/ [\d.]+$/.test(v))} value={split(pickType)} onChange={v => setParam('model_family', v)} />
        <MultiSelect label="Model" options={options?.family ?? []} value={split(pickModel)} onChange={v => setParam('family', v)} />
        <MultiSelect label="Quantisation" options={options?.quantisation ?? []} value={split(pickQuant)} onChange={v => setParam('quantisation', v)} />
        <button type="button" disabled={!FILTER_KEYS.some(k => searchParams.has(k))} onClick={() => { const next = new URLSearchParams(searchParams); FILTER_KEYS.forEach(k => next.delete(k)); setSearchParams(next) }}>Reset filters</button>
        </form>
      )}
      {gpus.length > 0 && <p className="muted">Only tests run on exactly {gpus.join(' + ')}: one ticked card is that card on its own, several are those cards together.</p>}
    </>
  )
  if (hostError) return <p className="error" role="alert">{hostError}</p>
  const cell = (p: Point | null, q: boolean) => p ? (() => { const to = typeof p.run_id === 'string' ? `/runs/${p.run_id}` : runsLink(p); return <><Link to={to}>{modelName(p)}</Link><TagChips tags={p.tags} /><div className="muted">{num(p.tps, 0)} tokens/s{q && p.quality !== undefined ? `, quality ${num(p.quality, 1)}` : ''}{p.bucket !== 'unknown' && `, ${p.bucket}`}</div></> })() : <span className="muted">no result</span>
  return (
    <section>
      <h1>Recommendations by task</h1>
      <p className="muted">Measure every model, engine, and GPU rig.</p>
      {filterForm}
      {gpuNone || (error && gpus.length > 0) ? <p>No speed tests were run on exactly {gpus.join(' + ')}.</p>
        : error ? <p className="error" role="alert">{error}</p>
        : !data && hosts?.length !== 0 ? <p>Loading.</p>
        : <>
      {tradeoff && ((tradeoff.shared_excluded ?? 0) > 0 || includeShared) && (
        <div className="panel" style={{ marginBottom: '1rem' }}>
          {includeShared ? <p className="muted" style={{ margin: 0 }}>Includes shared-load runs, which are slower than solo.</p> : <p className="muted" style={{ margin: 0 }}>Based on solo runs only. {tradeoff.shared_excluded} shared-load run{tradeoff.shared_excluded === 1 ? '' : 's'} are left out because several models were running at once, which slows each one down.</p>}
          <label style={{ marginTop: '0.5rem', display: 'inline-flex', alignItems: 'center', gap: '0.4rem' }}>
            <input type="checkbox" checked={includeShared} onChange={e => setIncludeShared(e.target.checked)} />
            Include shared-load runs
          </label>
        </div>
      )}
      <label>View<select value={costView ? 'cost' : 'speed'} onChange={e => { const next = new URLSearchParams(searchParams); if (e.target.value === 'cost') next.set('view', 'cost'); else next.delete('view'); setSearchParams(next) }}><option value="speed">Quality and speed</option><option value="cost">Cloud cost per run</option></select></label>
      {costView && <div className="panel"><h2>Cloud cost per run</h2><p className="muted">Compare runs with the same test, request count and token limits. Cloud speed reflects the network and provider load.</p>
        {costRuns.error && <p className="error" role="alert">{costRuns.error}</p>}
        <div className="scroll"><table><thead><tr><th>Model</th><th>Status</th><th>Quality (%)</th><th>Cost (US$)</th><th>Effective US$ per million output tokens</th></tr></thead><tbody>{(costRuns.data ?? []).map(r => <tr key={r.id}><td><Link to={`/runs/${r.id}`}>{r.family || r.model}</Link></td><td>{r.status}</td><td>{num(r.quality, 1)}</td><td>{Format_Cost(r)}</td><td>{r.summary?.cost?.usd != null && Number(r.summary.cost.output_tokens) > 0 ? (Number(r.summary.cost.usd) * 1000000 / Number(r.summary.cost.output_tokens)).toFixed(4) : 'no price set'}</td></tr>)}{costRuns.data?.length === 0 && <tr><td colSpan={5}>No cloud runs match.</td></tr>}</tbody></table></div></div>}
      {!costView && <>
      {!data && <p>No machines have been registered.</p>}
      {data && <>
      {ram && <p className="muted">Speed results are from hosts with {ram}. Quality scores do not depend on RAM, so they are not narrowed.</p>}
      {data.leaders && (data.leaders.quality || data.leaders.speed) && (
        <section className="panel" aria-labelledby="lean-heading">
          <h2 id="lean-heading">Quality-led and speed-led leaders</h2>
          <p className="muted">Quality against speed is a judgement, so both are shown. They can be different models, and neither is the single best.</p>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(18rem, 1fr))', gap: '1rem' }}>
            {([['quality', `Quality-led: best quality at ${data.leader_rules?.readable_tps ?? 20} tokens/s or faster`], ['speed', `Speed-led: fastest within ${data.leader_rules?.quality_margin ?? 5} quality points of the best`]] as const).map(([k, title]) => {
              const l = data.leaders?.[k]
              return <div key={k}><h3>{title}</h3>{l ? <>
                <p><strong><Link to={runsLink(l)}>{modelName(l)}</Link></strong><br />{num(l.point.tps, 1)} tokens/s, quality {num(l.point.quality, 1)}; {plural(l.point.runs, 'speed run')} on {plural(l.point.machines, 'machine')}</p>
                {(l.point.setups ?? []).length > 0 && <p className="muted">Tested on {(l.point.setups ?? []).slice(0, 4).map(s => `${s.host}: ${s.gpus}`).join('; ')}{(l.point.setups ?? []).length > 4 ? `; and ${(l.point.setups ?? []).length - 4} more` : ''}</p>}
                <Caveats p={l.point} total={data.sets_total} /></> : <p className="muted">No model is scored well enough to lead.</p>}</div>
            })}
          </div>
        </section>
      )}
      {data.overall && data.overall.leaders.length > 0 && (() => {
        const o = data.overall, top = o.leaders[0]
        const link = (w: Win) => <Link to={runsLink(w)}>{modelName(w)}</Link>
        return (
          <section className="panel hero" aria-labelledby="overall-heading">
            <h2 id="overall-heading">Overall leader{gpus.length ? `: ${gpus.join(' + ')}` : ''}</h2>
            <p><strong className="hero-name">{link(top)}</strong><br />{top.score !== undefined ? `balanced score ${top.score.toFixed(2)} (1.00 is best at both quality and speed); ${top.suits_all ? `suits all ${o.tags} task tags` : `no model is scored in all ${o.tags} task tags, so this is the best of those that cover the most (${top.tags_scored})`}. ` : ''}Won {top.wins} of {o.contests} contest{o.contests === 1 ? '' : 's'}: {top.quality_wins} for quality and {top.speed_wins} for speed{o.tied ? '. Others tie it on every measure; it leads on name' : ''}.</p>
            <p className="muted">The leader is the best all-rounder: each model's quality times its speed, each scaled to the best model in the same task tag, averaged over its tags (a tag with one model holds no contest). Each tag also holds two contests, best measured quality and fastest{top.tags_won.length ? `. Wins: ${top.tags_won.join(', ')}` : ''}. Quality means the quality sets that were run.</p>
            {!gpus.length && data.gpu_leaders.length > 1 && <details><summary>Leader for each GPU setup</summary>
              <div className="scroll"><table><thead><tr><th>GPUs</th><th>Leader</th><th className="r">Wins</th><th className="r">Contests</th></tr></thead>
                <tbody>{data.gpu_leaders.map(g => <tr key={g.gpu_mode}><td><button type="button" className="th" onClick={() => setGpus(gpuNames(g.gpu_mode))}>{g.gpu_mode}</button></td>
                  <td>{g.leader ? link(g.leader) : <span className="muted">no contest (fewer than two models)</span>}</td><td className="r">{g.leader?.wins ?? ''}</td><td className="r">{g.contests}</td></tr>)}</tbody></table></div>
            </details>}
            {o.leaders.length > 1 && <details><summary>All ranked models</summary>
              <div className="scroll"><table><thead><tr><th>Model</th>{o.leaders.some(w => w.score !== undefined) && <th className="r">Balanced</th>}{o.leaders.some(w => w.tags_scored !== undefined) && <th className="r">Tags</th>}<th className="r">Wins</th><th className="r">Quality</th><th className="r">Speed</th></tr></thead>
                <tbody>{o.leaders.map(w => <tr key={modelName(w)}><td>{link(w)}</td>{w.score !== undefined && <td className="r">{w.score.toFixed(2)}</td>}{w.tags_scored !== undefined && <td className="r">{w.tags_scored}/{o.tags}</td>}<td className="r">{w.wins}</td><td className="r">{w.quality_wins}</td><td className="r">{w.speed_wins}</td></tr>)}</tbody></table></div>
            </details>}
          </section>
        )
      })()}
      <h2>Best by task, and speed tradeoff</h2>
      <label className="params">Thinking<select value={thinking} onChange={e => setParam('thinking', e.target.value === 'on' ? ['on'] : [])}>
        <option value="off">Off</option><option value="on">On</option>
      </select></label>
      {methods.length > 0 && <p className="muted">Test versions in the tradeoff: {methods.map(([set, method], index) => <span key={set}>{index > 0 && ', '}{QUALITY_SETS[set] ?? set} <code title={method}>{method.slice(0, 8)}</code></span>)}</p>}
      {tradeoff && tradeoff.other_versions > 0 && <p className="muted">{num(tradeoff.other_versions, 0)} results from other test versions are excluded from chart scores.</p>}
      {tradeoffError && !tradeoffLoading ? <p className="error" role="alert">{tradeoffError}</p> :
        <TradeChart data={tradeoff ?? null} newKeys={known.current.size > 0 ? new Set([...keys].filter(k => !known.current.has(k))) : undefined} loading={tradeoffLoading || !tradeoff} />}
      <div className="scroll"><table><thead><tr><th>Task tag</th><th>Recommended (best all-round)</th><th>Best measured quality</th><th>Fastest</th><th className="r">Scored</th><th className="r">Unscored</th></tr></thead>
        <tbody>{data.results.map(r => <tr key={r.tag}><td>{r.tag}</td><td>{r.recommended ? <>{cell(r.recommended, true)}{r.recommended.balanced !== undefined && <span className="muted"> balanced {r.recommended.balanced.toFixed(2)}</span>}</> : <span className="muted">none</span>}</td><td>{cell(r.best_quality, true)}</td><td>{cell(r.fastest, false)}</td><td className="r">{r.scored}</td><td className="r">{r.unscored}</td></tr>)}</tbody></table></div>
      </>}
      <section aria-labelledby="reference-task-heading">
        <h2 id="reference-task-heading">Reference tasks</h2>
        <p>Measured profiles from LocalBench SMB and the Local-Bench Python port. These quality results do not require a speed run. Scores apply only to the recorded machine, suite, split and settings.</p>
        <p className="muted">SMB uses a weighted score out of 100. Local-Bench uses its mean scorer from 0 to 1, displayed out of 100. Binary cases passed are shown separately. Best measured marks retain ties within the same comparison group. Archive profiles without a known machine and lone profiles are unranked. Speed throughput is informational because its scorer does not check correctness.</p>
        {['localbench_smb', 'local_bench'].map(suite => <section key={suite} aria-label={suite === 'localbench_smb' ? 'LocalBench SMB tasks' : 'Local-Bench tasks'}>
          <h3>{suite === 'localbench_smb' ? 'LocalBench SMB' : 'Local-Bench'}</h3>
          <div className="scroll"><table>
            <caption className="sr">{suite === 'localbench_smb' ? 'LocalBench SMB reference tasks' : 'Local-Bench reference tasks'}</caption>
            <thead><tr><th scope="col">Task</th><th scope="col">Measured profiles</th></tr></thead>
            <tbody>{(referenceTasks ?? []).filter(task => task.suite === suite).map(task => <tr key={task.task_id}>
              <th scope="row">{task.label}{task.informational && <div className="muted">Informational, no quality ranking</div>}</th>
              <td>{task.profiles.length === 0 ? <span className="muted">No measured result</span> : <details>
                <summary>{task.profiles.length} measured profile{task.profiles.length === 1 ? '' : 's'}</summary>
                <div className="scroll" style={{ maxHeight: '32rem', overflow: 'auto' }}><table aria-label={`${task.label} measured profiles`}>
                  <thead><tr><th scope="col">Profile and evidence</th><th scope="col">{task.suite === 'localbench_smb' ? 'Weighted score' : 'Mean scorer × 100'}</th><th scope="col">Binary cases passed</th><th scope="col">Settings and provenance</th></tr></thead>
                  <tbody>{task.profiles.map(profile => <tr key={profile.run_id}>
                    <td><Link to={`/runs/${profile.run_id}`}>{profile.label || profile.model || 'Unnamed measured profile'}</Link>{profile.machine && <div>{profile.machine}</div>}<div className="muted">{profile.engine || 'Engine not recorded'}</div><div className="muted">{profile.source_path}</div>{profile.is_best && !task.informational && <strong>Best measured in comparison group</strong>}</td>
                    <td>{num(profile.score, 1)}/100</td><td>{profile.correct}/{profile.total}</td>
                    <td><details><summary>View recorded profile</summary><pre style={{ maxWidth: '40rem', maxHeight: '20rem', overflow: 'auto', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{JSON.stringify({ comparison_group: profile.comparison_key, settings: profile.settings, hardware: profile.hardware, provenance: profile.provenance, task_evidence: profile.extra }, null, 2)}</pre></details></td>
                  </tr>)}</tbody>
                </table></div>
              </details>}</td>
            </tr>)}</tbody>
          </table></div>
        </section>)}
        <p className="muted">LocalBench SMB © 2026 LocalBench Contributors and Local-Bench Python port © 2026 Jatin Pandey, both MIT. <a href="https://github.com/atxatlarge-code/localbench-smb/tree/01b73ecaae4ab681a99b3771e54a5250ae905899">Pinned SMB source</a>; <a href="https://github.com/satiricalguru/Local-Bench/tree/c3c80b713ca9c74dbc8c6b8acd6e987d8a8ed3ad">pinned Local-Bench source</a>.</p>
      </section>
      </>}
      <details className="more"><summary>How this is worked out</summary>
        <p className="muted">Data-driven starting point from measured results. Best quality needs a quality score; the fastest model includes unscored ones. This is not a substitute for a reviewed recommendation, and quality here means the quality sets that were run, not every kind of task.</p>
      <div className="explanation" role="note">
        <p><strong>Scored</strong> means the model has at least one quality test result (for example tool calling or coding) on the current test version, so it can be ranked on quality. <strong>Unscored</strong> means only speed was measured, so it is shown but not ranked on quality.</p>
      </div>
      </details>
      </>}
    </section>
  )
}
