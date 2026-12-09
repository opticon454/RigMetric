import { useEffect, useMemo, useState } from 'react'
import { DndContext, KeyboardSensor, PointerSensor, closestCenter, useSensor, useSensors, type DragEndEvent } from '@dnd-kit/core'
import { SortableContext, arrayMove, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { Link } from 'react-router-dom'
import { api, type Host, type Job, type TestDef, type CloudEstimate } from '../api'
import { useMe } from '../auth'
import { useFetch } from '../hooks'
import { useLiveRefresh } from '../live'
import { Format_Estimate } from '../format'
import engineModelSupport from '../engine-model-support.json'

interface EngineChoice { cloud?: boolean; provider_id?: string; model_id?: string; name?: string; engine?: string; engine_version?: string; base_url?: string; model?: string; models?: string[]; status?: string; sources?: string[]; runnable?: boolean; unavailable_reason?: string; gpu_select?: boolean }
interface CatalogModel { name: string; format: string; size_bytes: number; parts?: string }
const Engine_Status = (e: EngineChoice) => e.unavailable_reason ?? e.status?.replaceAll('_', ' ') ?? 'configured'
const Engine_Label = (e: EngineChoice) => e.cloud ? `${e.engine || e.name} / ${e.model}` : e.engine || e.name || 'Engine'
function Group_Models(models: CatalogModel[]): CatalogModel[] {
  const groups = new Map<string, CatalogModel & { shardNumbers?: Set<number>; shardTotal?: number; sharded?: boolean }>()
  for (const model of models) {
    const shard = model.name.match(/-(\d+)-of-(\d+)(?=\.[^.]+$)/i)
    const name = shard ? model.name.replace(/-\d+-of-\d+(?=\.[^.]+$)/i, '') : model.name
    const key = `${model.format}:${name.toLowerCase()}`
    let group = groups.get(key)
    if (!group) {
      group = { ...model, name, size_bytes: 0 }
      groups.set(key, group)
    }
    if (shard) {
      group.sharded = true
      group.shardNumbers ??= new Set()
      group.shardTotal = Math.max(group.shardTotal ?? 0, Number(shard[2]))
      const number = Number(shard[1])
      if (!group.shardNumbers.has(number)) {
        group.shardNumbers.add(number)
        group.size_bytes += model.size_bytes
      }
    } else {
      group.size_bytes = Math.max(group.size_bytes, model.size_bytes)
    }
  }
  return [...groups.values()].map(({ shardNumbers, shardTotal, sharded, ...model }) => ({
    ...model,
    ...(sharded ? { parts: `${shardNumbers?.size ?? 0}/${shardTotal} files` } : {}),
  }))
}
function Engine_Models(engine: EngineChoice | undefined, endpoints: { base_url: string; models: string[] }[], inventory: CatalogModel[], baseURL = engine?.base_url) {
  const available = [...new Set(endpoints.filter(e => e.base_url === baseURL).flatMap(e => e.models))]
  const supported = [...new Set(engine?.models ?? [])]
  const families = (engineModelSupport as Record<string, string[]>)[engine?.engine?.toLowerCase() ?? ''] ?? []
  const installed = inventory.filter(model => families.some(family => model.name.toLowerCase().includes(family))).map(model => model.name)
  if (engine?.cloud) return supported
  return [...new Set([...available.filter(m => !supported.length || supported.includes(m)), ...installed])]
}

interface Step { uid: string; test: string; params: string }
let counter = 0
const uid = () => `s${++counter}`

function Row({ step, def, index, last, onParams, onRemove, onMove, missing }: { step: Step; def: TestDef | undefined; index: number; last: boolean; onParams: (v: string) => void; onRemove: () => void; onMove: (d: number) => void; missing: string[] }) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({ id: step.uid })
  let valid = true
  try { JSON.parse(step.params || '{}') } catch { valid = false }
  return (
    <li ref={setNodeRef} style={{ transform: CSS.Transform.toString(transform), transition }} className={`step ${isDragging ? 'dragging' : ''}`}>
      <div className="step-head">
        <button type="button" className="handle" aria-label={`Drag ${def?.title ?? step.test} to reorder. Press space, then the arrow keys.`} ref={setActivatorNodeRef} {...attributes} {...listeners}>⠿</button>
        <strong>{index + 1}. {def?.title ?? step.test}</strong>
        <code>{step.test}</code>
        <span className="muted">{def?.group}</span>
        <span className="spacer" />
        <button type="button" onClick={() => onMove(-1)} disabled={index === 0} aria-label="Move up">↑</button>
        <button type="button" onClick={() => onMove(1)} disabled={last} aria-label="Move down">↓</button>
        <button type="button" onClick={onRemove} aria-label={`Remove ${def?.title ?? step.test}`}>Remove</button>
      </div>
      {missing.length > 0 && <p className="warn" role="note">The selected host cannot run this: it lacks {missing.join(', ')}.</p>}
      <label className="params">Parameters (JSON)<textarea rows={Math.min(8, step.params.split('\n').length)} value={step.params} onChange={e => onParams(e.target.value)} aria-invalid={!valid} spellCheck={false} /></label>
      {!valid && <p className="error">Not valid JSON.</p>}
    </li>
  )
}

export default function RunTests() {
  const me = useMe()
  const cloudAllowed = me?.mode === 'multi' || me?.mode === 'shared'
  const tests = useFetch<TestDef[]>('/api/tests')
  const hosts = useFetch<Host[]>('/api/hosts')
  const plans = useFetch<{ id: string; name: string; is_template: boolean; steps: { test: string; params?: Record<string, any> }[] }[]>('/api/plans')
  const jobs = useFetch<Job[]>('/api/jobs?limit=20')
  const [steps, setSteps] = useState<Step[]>([])
  const [name, setName] = useState('')
  const [templateName, setTemplateName] = useState('')
  const [hostId, setHostId] = useState('')
  const [mode, setMode] = useState<'now' | 'once' | 'cron'>('now')
  const [runAt, setRunAt] = useState('')
  const [cron, setCron] = useState('0 2 * * *')
  const [tz, setTz] = useState('Australia/Perth')
  const [discord, Set_Discord] = useState('default')
  const [misfire, setMisfire] = useState('skip')
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const [review, setReview] = useState<{ signature: string; estimate: CloudEstimate } | null>(null)
  const [selectedEndpoint, setSelectedEndpoint] = useState('')
  const [selectedModel, setSelectedModel] = useState('')
  const [selectedEngine, setSelectedEngine] = useState('')
  const [contextTokens, setContextTokens] = useState('')
  const [gpus, setGpus] = useState<string[]>([])
  const [targets, setTargets] = useState<Array<{ engine: string; model: string; base_url: string }>>([{ engine: '', model: '', base_url: '' }])
  const hasSpeedMulti = steps.some(s => s.test === 'speed.multi')
  const addTarget = () => setTargets(t => [...t, { engine: '', model: '', base_url: '' }])
  const removeTarget = (i: number) => setTargets(t => t.length > 1 ? t.filter((_, idx) => idx !== i) : t)
  const updateTarget = (i: number, field: 'engine' | 'model' | 'base_url', value: string) => setTargets(t => t.map((tgt, idx) => idx === i ? { ...tgt, ...(field === 'engine' ? { model: '', base_url: '' } : field === 'base_url' ? { model: '' } : {}), [field]: value } : tgt))
  useLiveRefresh(['job.queued', 'job.started', 'job.progress', 'job.finished', 'job.deleted', 'job.waiting', 'job.interrupted', 'host.online', 'host.offline'], () => { void jobs.reload(); void hosts.reload() })
  useEffect(() => { if (!hostId && hosts.data?.length) setHostId(hosts.data[0].id) }, [hosts.data, hostId])
  useEffect(() => { setSelectedEndpoint(''); setSelectedModel(''); setSelectedEngine(''); setGpus([]); setTargets([{ engine: '', model: '', base_url: '' }]) }, [hostId])

  const byId = useMemo(() => new Map((tests.data ?? []).map(t => [t.id, t])), [tests.data])
  const host = hosts.data?.find(h => h.id === hostId)
  const caps = new Set<string>(host?.hardware?.agent?.capabilities ?? [])
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 4 } }), useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }))
  const add = (t: TestDef) => setSteps(s => [...s, { uid: uid(), test: t.id, params: JSON.stringify(t.params, null, 2) }])
  const standardTests = (tests.data ?? []).filter(t => t.group !== 'Public benchmarks')
  const addAll = () => setSteps(s => {
    const added = new Set(s.map(step => step.test))
    return [...s, ...standardTests.filter(t => !added.has(t.id)).map(t => ({ uid: uid(), test: t.id, params: JSON.stringify(t.params, null, 2) }))]
  })
  const onDragEnd = (e: DragEndEvent) => {
    if (!e.over || e.active.id === e.over.id) return
    setSteps(s => arrayMove(s, s.findIndex(x => x.uid === e.active.id), s.findIndex(x => x.uid === e.over!.id)))
  }
  const move = (i: number, d: number) => setSteps(s => arrayMove(s, i, i + d))
  const grouped = useMemo(() => { const g = new Map<string, TestDef[]>(); for (const t of tests.data ?? []) g.set(t.group, [...(g.get(t.group) ?? []), t]); return [...g.entries()] }, [tests.data])

  const catalog = host?.hardware?.catalog
  const endpoints = (catalog?.endpoints ?? []) as { base_url: string; models: string[]; source: string }[]
  const allModels = Group_Models((catalog?.models ?? []) as CatalogModel[])
  const rawEngines = (host?.hardware?.agent?.engines ?? catalog?.engines ?? []) as Array<EngineChoice | string>
  const engines: EngineChoice[] = rawEngines.map(e => typeof e === 'string' ? { name: e, engine: e } : e)
  const activeEngine = selectedEngine ? engines.find(e => e.name === selectedEngine) : engines[0]
  const engineEndpoints = endpoints.filter(e => e.base_url === activeEngine?.base_url)
  const chosen = engineEndpoints.find(e => e.base_url === (selectedEndpoint || activeEngine?.base_url))
  const models = Engine_Models(activeEngine, endpoints, allModels, chosen?.base_url)
  const summaryEndpoint = selectedEndpoint || activeEngine?.base_url || ''
  const summaryModel = selectedModel || activeEngine?.model || ''
  const hostGpus = ((host?.hardware as any)?.gpus ?? []) as { uuid: string; index: number; name: string; vram_mib?: number }[]
  const cloudTarget = !!(host?.profile?.cloud || activeEngine?.cloud)
  const canPickGpus = activeEngine?.gpu_select === true
  const chosenGpus = canPickGpus ? gpus.filter(u => hostGpus.some(g => g.uuid === u)) : []

  const build = (): { test: string; params: unknown }[] | string => {
    if (steps.length === 0) return 'Add at least one test.'
    if (contextTokens && (!Number.isSafeInteger(Number(contextTokens)) || Number(contextTokens) <= 0)) return 'Context must be a positive whole number of tokens.'
    const out = []
    for (const s of steps) {
      try {
        const p = JSON.parse(s.params || '{}')
        if (activeEngine?.name && !('engine' in p)) p.engine = activeEngine.name
        const targetEngine = engines.find(e => e.name === p.engine)
        if (targetEngine?.runnable === false) return `${targetEngine.name} is ${Engine_Status(targetEngine)}. Choose a ready engine.`
        if (selectedEndpoint && !('base_url' in p)) p.base_url = selectedEndpoint
        if (selectedModel && !('model' in p)) p.model = selectedModel
        if (contextTokens && !('context' in p)) p.context = Number(contextTokens)
        if (chosenGpus.length > 0 && s.test !== 'speed.multi' && !('gpus' in p)) p.gpus = chosenGpus
        if (s.test === 'speed.multi') {
          const valid = targets.filter(t => t.engine)
          if (valid.length < 2) return 'Several models at once needs two targets. Add a second target or remove that test.'
          if (valid.some(t => engines.find(e => e.name === t.engine)?.runnable === false)) return 'Choose ready engines for every target.'
          if (valid.length > 0) p.targets = valid.map(t => ({ engine: t.engine, model: t.model, base_url: t.base_url || undefined }))
        }
        out.push({ test: s.test, params: p })
      } catch { return `Parameters for ${byId.get(s.test)?.title ?? s.test} are not valid JSON.` }
    }
    return out
  }
  const templates = (plans.data ?? []).filter(p => p.is_template)
  const loadTemplate = (id: string) => {
    const p = templates.find(x => x.id === id)
    if (!p) return
    setName(p.name); setTemplateName(p.name); setMessage(null)
    setSteps(p.steps.map(s => ({ uid: uid(), test: s.test, params: JSON.stringify(s.params ?? byId.get(s.test)?.params ?? {}, null, 2) })))
    const multi = p.steps.find(s => s.test === 'speed.multi')?.params?.targets
    if (multi?.length) setTargets(multi.map((t: any) => ({ engine: t.engine ?? '', model: t.model ?? '', base_url: t.base_url ?? '' })))
  }
  // A template keeps only what is written in each step, not the host, engine or model currently selected.
  const saveTemplate = async () => {
    setMessage(null)
    if (steps.length === 0) { setMessage({ ok: false, text: 'Add at least one test.' }); return }
    if (!templateName.trim()) { setMessage({ ok: false, text: 'Give the template a name first.' }); return }
    let built
    try {
      built = steps.map(s => {
        const params = JSON.parse(s.params || '{}')
        const chosenTargets = targets.filter(t => t.engine)
        if (s.test === 'speed.multi') {
          if (chosenTargets.length > 1) params.targets = chosenTargets.map(t => ({ engine: t.engine, model: t.model, base_url: t.base_url || undefined }))
          else delete params.targets
        }
        return { test: s.test, params }
      })
    } catch { setMessage({ ok: false, text: 'Fix the parameters that are not valid JSON first.' }); return }
    try {
      const plan = await api('/api/plans', { method: 'POST', json: { name: templateName.trim(), steps: built, template: true } })
      void plans.reload()
      setMessage({ ok: true, text: `Saved the template "${plan.name}".` })
    } catch (e: any) { setMessage({ ok: false, text: e.message }) }
  }
  const run = async (action: 'go', confirmed = false) => {
    setMessage(null)
    const built = build()
    if (typeof built === 'string') { setMessage({ ok: false, text: built }); return }
    if (action === 'go' && cloudTarget && !cloudAllowed) { setMessage({ ok: false, text: 'Cloud runs require multi-user or shared-password mode. Set RIGMETRIC_SHARED_SECRET=true and an access password.' }); return }
    if (!hostId && action === 'go') { setMessage({ ok: false, text: 'Choose a host.' }); return }
    try {
      if (action === 'go' && (host?.profile?.cloud || built.some(s => String((s.params as any)?.engine ?? '').startsWith('cloud-')))) {
        const estimate = await api<CloudEstimate>('/api/cloud-estimate', { method: 'POST', json: { host_id: hostId, steps: built } })
        const signature = JSON.stringify({ hostId, built, mode, runAt, cron, tz, misfire })
        if (estimate.cloud && (!confirmed || review?.signature !== signature || JSON.stringify(review.estimate) !== JSON.stringify(estimate))) {
          setReview({ signature, estimate }); return
        }
      }
      if (mode !== 'now') {
        if (!name.trim()) { setMessage({ ok: false, text: 'Give the plan a name first.' }); return }
        const plan = await api('/api/plans', { method: 'POST', json: { name: name.trim(), steps: built } })
        void plans.reload()
        if (mode === 'once') {
          if (!runAt) { setMessage({ ok: false, text: 'Choose a date and time.' }); return }
          const iso = new Date(runAt).toISOString()   // the local time the person picked, with its offset
          await api('/api/schedules', { method: 'POST', json: { plan_id: plan.id, host_id: hostId, kind: 'once', run_at: iso, misfire, cloud_confirmed: confirmed, discord_notifications: discord === 'default' ? null : discord === 'on' } })
        } else {
          await api('/api/schedules', { method: 'POST', json: { plan_id: plan.id, host_id: hostId, kind: 'cron', cron, tz, misfire, cloud_confirmed: confirmed, discord_notifications: discord === 'default' ? null : discord === 'on' } })
        }
        setMessage({ ok: true, text: 'Scheduled. See Schedules for the next run time.' })
      } else {
        await api('/api/jobs', { method: 'POST', json: { host_id: hostId, steps: built, cloud_confirmed: confirmed, discord_notifications: discord === 'default' ? null : discord === 'on' } })
        setMessage({ ok: true, text: 'Queued. It starts as soon as the host is free.' })
      }
      setReview(null)
      void jobs.reload()
    } catch (e: any) { setMessage({ ok: false, text: e.message }) }
  }

  return (
    <section>
      <h1>Run tests</h1>
      <div className="panel">
        <h2>1. Where and when</h2>
        {host && <div className="panel run-target"><h2>Target</h2>
          <label>Host<select value={hostId} onChange={e => setHostId(e.target.value)}>{(hosts.data ?? []).map(h => <option key={h.id} value={h.id}>{h.name} {h.online ? '' : '(offline)'}</option>)}</select></label>
          {engines.length > 0 && <label>Engine<select value={activeEngine?.name ?? ''} onChange={e => { setSelectedEngine(e.target.value); setSelectedEndpoint(''); setSelectedModel('') }}>{engines.map(e => <option key={e.name} value={e.name} disabled={e.runnable === false}>{Engine_Label(e)}{e.status ? ` (${Engine_Status(e)})` : ''}</option>)}</select></label>}
          {cloudTarget && !cloudAllowed && <p className="notice-box"><strong>Cloud runs are unavailable.</strong> Set <code>RIGMETRIC_SHARED_SECRET=true</code> and an access password, or enable multi-user mode. Open and development modes cannot run paid tests.</p>}
          {host.profile?.cloud && <p className="notice-box">Cloud host: speed includes network latency and provider load. No GPU is measured.</p>}
          {hostGpus.length > 0 && <fieldset className="gpu-pick"><legend>GPUs</legend>
            {hostGpus.map(g => <label key={g.uuid} className="check"><input type="checkbox" disabled={!canPickGpus} checked={chosenGpus.includes(g.uuid)} onChange={e => setGpus(x => e.target.checked ? [...x, g.uuid] : x.filter(u => u !== g.uuid))} /> GPU {g.index}: {g.name}{g.vram_mib ? ` (${Math.round(g.vram_mib / 1024)} GB)` : ''}</label>)}
            <p className="muted help">{!canPickGpus ? `${activeEngine?.engine ?? 'This engine'} cannot be restricted to chosen GPUs until it has a gpu_cmd in the agent configuration, so tests use whatever GPUs it is already on.` : chosenGpus.length === 0 ? 'None chosen: the engine uses its usual GPUs. Tick one or more to restart it on only those.' : `The engine is restarted on ${chosenGpus.length} GPU${chosenGpus.length > 1 ? 's' : ''} before the tests run.`}</p>
          </fieldset>}
          <p className="muted">Tests will run on {host.name} using {activeEngine?.engine ?? '—'} with model {summaryModel || '—'} at {summaryEndpoint || '—'}</p>
        </div>}
        <div className="filters">
          <label>Context (tokens)<select value={contextTokens} onChange={e => setContextTokens(e.target.value)}><option value="">Use engine configuration</option>{[1024, 2048, 4096, 8192, 16384, 32768, 65536, 131072, 262144, 524288, 1048576, 2097152, 4194304, 8388608, 10000000].map(tokens => <option key={tokens} value={tokens}>{tokens.toLocaleString('en-AU')}</option>)}</select></label>
          <label>Plan name<input value={name} onChange={e => setName(e.target.value)} placeholder="for example Nightly speed" /></label>
          {(catalog || activeEngine?.cloud) && <><label>Engine endpoint<select value={selectedEndpoint || activeEngine?.base_url || ''} onChange={e => { setSelectedEndpoint(e.target.value); setSelectedModel('') }}>{engineEndpoints.map(e => <option key={e.base_url} value={e.base_url}>{e.base_url} ({e.source})</option>)}</select></label>
            <label>Model<select value={selectedModel} onChange={e => setSelectedModel(e.target.value)}><option value="">{models.length ? 'Choose' : 'No models available for this engine'}</option>{models.map(m => <option key={m} value={m}>{m}</option>)}</select></label></>}
          {!catalog && !activeEngine?.cloud && hostId && <p className="muted">This host has no catalog. Set model_paths in the agent config to discover models.</p>}
          <label>Discord notifications<select value={discord} onChange={e => Set_Discord(e.target.value)}><option value="default">Use defaults</option><option value="on">Enabled</option><option value="off">Disabled</option></select></label>
          <label>When<select value={mode} onChange={e => setMode(e.target.value as any)}><option value="now">Run now</option><option value="once">Once, at a set time</option><option value="cron">Repeat on a schedule</option></select></label>
          {mode === 'once' && <label>Date and time<input type="datetime-local" value={runAt} onChange={e => setRunAt(e.target.value)} /></label>}
          {mode === 'cron' && <><label>Cron (minute hour day month weekday)<input value={cron} onChange={e => setCron(e.target.value)} /></label><label>Time zone<input value={tz} onChange={e => setTz(e.target.value)} /></label></>}
          {mode !== 'now' && <label>If the server was down at that time<select value={misfire} onChange={e => setMisfire(e.target.value)}><option value="skip">Skip it and record that it was missed</option><option value="run_late">Run it late</option></select></label>}
        </div>
        {activeEngine?.runnable === false && <p className="warn" role="note">{activeEngine.name} is {Engine_Status(activeEngine)}. Choose a ready engine to run tests.</p>}
        {engines.length === 0 && <p className="warn" role="note">This host has not reported any engine. Update its agent and set an engine in its config.</p>}
      </div>
      <div className="builder">
        <div className="panel"><div className="row"><h2>2. Choose tests</h2><button type="button" onClick={addAll} disabled={!standardTests.some(t => !steps.some(s => s.test === t.id))}>Add all standard tests</button></div>
          <label className="params">Test template<select defaultValue="" onChange={e => loadTemplate(e.target.value)} disabled={!templates.length}>
            <option value="">{templates.length ? 'Choose a template' : 'No templates saved yet'}</option>{templates.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
          {grouped.map(([group, list]) => (
            <div key={group}><h3>{group}</h3>
              <ul className="plain catalogue">{list.map(t => (
                <li key={t.id}><div><strong>{t.title}</strong> <code>{t.id}</code><div className="muted">{t.description}</div></div><button type="button" onClick={() => add(t)} aria-label={`Add ${t.title}`}>Add</button></li>))}</ul></div>))}
        </div>
        <div className="panel"><h2>3. Order them</h2>
          {steps.length === 0 && <p className="muted">Nothing chosen yet. Add tests from the left, then drag them (or use the arrows) into the order they should run.</p>}
          <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={onDragEnd}>
            <SortableContext items={steps.map(s => s.uid)} strategy={verticalListSortingStrategy}>
              <ol className="steps">{steps.map((s, i) => {
                const def = byId.get(s.test)
                const missing = (def?.needs ?? []).filter(n => n !== 'engine_control' && caps.size > 0 && !caps.has(n))
                return <Row key={s.uid} step={s} def={def} index={i} last={i === steps.length - 1} missing={missing} onParams={v => setSteps(x => x.map(y => y.uid === s.uid ? { ...y, params: v } : y))} onRemove={() => setSteps(x => x.filter(y => y.uid !== s.uid))} onMove={d => move(i, d)} />
              })}</ol>
            </SortableContext>
          </DndContext>
          {hasSpeedMulti && <div className="panel targets-editor"><h3>speed.multi targets</h3>
            <p className="muted">All targets start together and share the machine, so these results are recorded as shared-load results and are kept out of solo recommendations.</p>
            <ul className="target-list">{targets.map((tgt, i) => <li key={i} className="target-row">
              <label>Engine<select value={tgt.engine} onChange={e => updateTarget(i, 'engine', e.target.value)}>
                <option value="">Choose</option>{engines.map(e => <option key={e.name} value={e.name} disabled={e.runnable === false}>{Engine_Label(e)}{e.status ? ` (${Engine_Status(e)})` : ''}</option>)}</select></label>
              <label>Model<select value={tgt.model} onChange={e => updateTarget(i, 'model', e.target.value)}>{(() => {
                const engine = engines.find(e => e.name === tgt.engine)
                const choices = Engine_Models(engine, endpoints, allModels, tgt.base_url || engine?.base_url)
                return choices.length > 0 ? <><option value="">Choose</option>{choices.map(m => <option key={m} value={m}>{m}</option>)}</> : <option value="">No models available for this engine</option>
              })()}</select></label>
              <label>Base URL<input type="text" value={tgt.base_url} onChange={e => updateTarget(i, 'base_url', e.target.value)} placeholder="Override endpoint" /></label>
              <button type="button" onClick={() => removeTarget(i)} disabled={targets.length <= 1} aria-label="Remove target">Remove</button>
            </li>)}
            </ul>
            <button type="button" onClick={addTarget} disabled={targets.some(t => !t.engine)}>+ Add target (minimum 2)</button>
          </div>}
          {review && <div className="notice-box" role="region" aria-label="Cloud cost estimate"><h3>Estimated cloud cost</h3><p><strong>{Format_Estimate(review.estimate)}</strong>{mode !== 'now' ? ' per scheduled execution' : ' for this plan'}.</p>
            {review.estimate.steps.map((e, i) => <p key={i}>{e.provider} / {e.model}: about {e.requests} requests. {e.assumptions} {!e.budget_enabled && <strong>Budgets are off for this provider. No spend limit is enforced.</strong>}</p>)}
            <p>{review.estimate.note}</p><button type="button" className="primary" disabled={cloudTarget && !cloudAllowed} onClick={() => void run('go', true)}>Confirm paid run</button><button type="button" onClick={() => setReview(null)}>Cancel</button></div>}
          {/* Sticky only once there are steps, so an empty list and its heading are never covered. */}
          <div className={`row${steps.length ? ' sticky-bar at-bottom' : ''}`}>
            <p className="muted">Tests will run on {host?.name ?? '—'} using {activeEngine?.engine ?? '—'} with model {summaryModel || '—'} at {summaryEndpoint || '—'}</p>
            <button type="button" className="primary" disabled={cloudTarget && !cloudAllowed} onClick={() => void run('go')}>{mode === 'now' ? 'Run now' : 'Create schedule'}</button>
            <label className="inline">Template name<input value={templateName} onChange={e => setTemplateName(e.target.value)} /></label>
            <button type="button" onClick={() => void saveTemplate()}>Save as template</button>
          </div>
          {message && <p className={message.ok ? 'ok' : 'error'} role={message.ok ? 'status' : 'alert'}>{message.text}{message.ok && <> <Link to="/schedules">See the queue</Link></>}</p>}
        </div>
      </div>
    </section>
  )
}
