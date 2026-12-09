import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import HostDetail from './HostDetail'
import EngineKeys from '../components/EngineKeys'
import { HostDiscovery } from '../components/DiscoverySettings'
import { api, type Host } from '../api'
import { useCan } from '../auth'
import { duration, when, Format_OSRelease } from '../format'
import { useFetch } from '../hooks'
import { useLiveRefresh, useLiveTelemetry } from '../live'

const METRICS: Record<string, [string, string]> = { power_w: ['power', ' W'], temp_c: ['temp', ' °C'], util_pct: ['load', '%'] }
// "gpu0.temp_c" reads as "GPU 0 temp" with " °C"; a key it does not know keeps its own words.
function Gauge_Label(k: string): [string, string] {
  const dot = k.indexOf('.'), device = k.slice(0, dot), m = METRICS[k.slice(dot + 1).replace(/^package_/, '')]
  if (dot < 0 || !m) return [k.replaceAll('.', ' ').replaceAll('_', ' '), '']
  return [`${device === 'cpu' ? 'CPU' : device.replace(/^gpu(\d+)$/, 'GPU $1')} ${m[0]}`, m[1]]
}

function Gauges({ name }: { name: string }) {
  const latest = useLiveTelemetry(name)
  const keys = Object.keys(latest).filter(k => /\.(power_w|temp_c|util_pct)$|package_power_w|package_temp_c/.test(k)).sort()
  if (keys.length === 0) return null
  return <ul className="gauges" aria-label={`Live readings for ${name}`}>{keys.map(k => { const [label, unit] = Gauge_Label(k); return <li key={k}><span>{label}</span> <strong>{latest[k] === null ? 'n/a' : `${Math.round(latest[k]!)}${unit}`}</strong></li> })}</ul>
}

function ConfirmRemoveDialog({ host, resultsCount: rc, onCancel, onConfirm }: { host: Host; resultsCount: number | null; onCancel: () => void; onConfirm: (deleteResults: boolean, count: number) => void }) {
  const cancelRef = useRef<HTMLButtonElement>(null)
  const [resultsCount, setResultsCount] = useState<number | null>(rc)
  const [deleting, setDeleting] = useState(false)
  const [deleteResults, setDeleteResults] = useState(false)
  useEffect(() => {
    if (resultsCount === null) {
      cancelRef.current?.focus()
      api<{ count: number }>(`/api/hosts/${host.id}/results-count`).then(r => setResultsCount(r.count)).catch(() => setResultsCount(0))
    }
  }, [host.id, resultsCount])
  if (resultsCount === null) return null
  return (
    <div className="overlay" role="dialog" aria-modal="true" aria-labelledby="confirm-remove-title">
      <div className="panel narrow" role="alertdialog" aria-labelledby="confirm-remove-title" aria-describedby="confirm-remove-desc">
        <h2 id="confirm-remove-title">Remove {host.name}?</h2>
        <p id="confirm-remove-desc">This host has {resultsCount} results.</p>
        <label className="inline"><input type="checkbox" checked={deleteResults} onChange={e => setDeleteResults(e.target.checked)} /> Also delete its {resultsCount} results (runs, samples, telemetry). This cannot be undone.</label>
        <div className="row">
          <button ref={cancelRef} type="button" onClick={onCancel}>Cancel</button>
          <button type="button" disabled={deleting} onClick={async () => { setDeleting(true); try { await onConfirm(deleteResults, resultsCount) } finally { setDeleting(false) } }}>Remove</button>
        </div>
      </div>
    </div>
  )
}

function HostCard({ host, onChange, onInspect, pendingToken }: { host: Host; onChange: () => void; onInspect: () => void; pendingToken: string | undefined }) {
  const admin = useCan('admin')
  const hw = host.hardware ?? {}
  const osRelease = Format_OSRelease(hw.os_release)
  const caps = new Set<string>(hw.agent?.capabilities ?? [])
  const power = host.profile?.power
  const [maint, setMaint] = useState(!!host.profile?.maintenance)   // responds at once; the server's answer then confirms or reverts it
  useEffect(() => setMaint(!!host.profile?.maintenance), [host.profile?.maintenance])
  const [removing, setRemoving] = useState(false)
  const [keysOpen, setKeysOpen] = useState(false)
  const [deletedCount, setDeletedCount] = useState<number | null>(null)
  const [uninstalling, setUninstalling] = useState(false)
  const [uninstallMsg, setUninstallMsg] = useState<string | null>(null)
  const [updateMsg, setUpdateMsg] = useState<string | null>(null)
  const pendingUpdate = host.profile?.update_pending
  const lastUpdate = host.profile?.last_update
  return (
    <article className="card host">
      {pendingToken && <div className="notice-box" role="status"><p><strong>Token for {host.name}</strong> (shown once, keep it safe):</p><code className="token">{pendingToken}</code><p className="muted">Set it as <code>RIGMETRIC_AGENT_TOKEN</code> for the agent. Uptime and recovery for this host are tracked by the server.</p></div>}
      <div className="host-id">
      <h2><button type="button" className="link" aria-haspopup="dialog" onClick={onInspect}>{host.name}</button> <span className={`status ${host.online ? 'complete' : 'failed'}`}>{host.online ? 'online' : 'offline'}</span>{host.profile?.cloud && <span className="status complete">cloud</span>}{host.in_outage && <span className="status failed">outage</span>}{host.profile?.maintenance && <span className="status skipped">maintenance</span>}</h2>
      {(pendingUpdate || host.update_available) && <div className="host-update" role="status">
        <span className={`status ${pendingUpdate ? 'measuring' : 'interrupted'}`} title={pendingUpdate ? 'Starts when this host has no running job. New jobs on this host wait until it is done.' : 'A newer agent build is available on this server'}>{pendingUpdate ? 'Update pending' : host.latest_agent_version && host.latest_agent_version !== 'dev' ? `Update available (${host.latest_agent_version})` : 'Update available'}</span>
        {admin && (pendingUpdate
          ? <button type="button" onClick={async () => { try { await api(`/api/hosts/${host.id}/update`, { method: 'DELETE' }) } catch { /* the next refresh shows the real state */ } onChange() }}>Cancel agent update</button>
          : <button type="button" onClick={async () => { setUpdateMsg(null); try { await api(`/api/hosts/${host.id}/update`, { method: 'POST' }) } catch (e) { setUpdateMsg(String(e)) } onChange() }}
              title="Updates the agent from this server when the host has no running job">Update agent when idle</button>)}
      </div>}
      <p className="muted" title={hw.agent?.sha256 ? `Build ${hw.agent.sha256}` : undefined}>Version: {Agent_Version(hw.agent)}</p>
      <p className="muted" style={{ whiteSpace: 'nowrap' }}>Last seen: {when(host.last_seen)}</p>
      <p className="muted">Runs: {host.queued} queued{host.running_job ? ', a job is running' : ''}. Power cycling: {power?.enabled ? (power.dry_run ? 'dry run only' : 'enabled') : 'off'}.</p>
      </div>
      <ul className="plain host-specs">
        <li>{host.os ?? 'not connected yet'} {host.arch} {osRelease ? `· ${osRelease}` : ''}</li>
        {hw.cpu?.model && <li>{hw.cpu.model}{hw.cpu.threads ? `, ${hw.cpu.threads} threads` : ''}</li>}
        {hw.board && <li>{hw.board.board_vendor ?? hw.board.system_vendor} {hw.board.board_name ?? hw.board.product_name}</li>}
        {hw.memory_total_kib && (() => {
          const gb = Math.round(hw.memory_total_kib / 1048576)
          const dimms = hw.dimms
          if (!dimms?.length) return <li>{gb} GB memory</li>
          const groups: Record<string, any> = {}
          for (const d of dimms) {
            const key = d.manufacturer + '|' + d.part_number + '|' + (d.size_mib ?? d.size) + '|' + (d.configured_speed_mhz ?? d.configured_speed)
            if (!groups[key]) groups[key] = { count: 0, manufacturer: d.manufacturer ?? '', part_number: d.part_number ?? '', size: typeof d.size_mib === 'number' ? `${Math.round(d.size_mib / 1024)} GB` : d.size ?? 'capacity not reported' }
            groups[key].count++
          }
          const parts = Object.values(groups).map((g: any) => `${g.count} x ${g.size} ${g.manufacturer} ${g.part_number}`.trim())
          const speed = typeof dimms[0].configured_speed_mhz === 'number' ? `${dimms[0].configured_speed_mhz} MT/s` : dimms[0].configured_speed ?? 'not reported'
          return <li>{gb} GB memory in {dimms.length} modules ({parts.join('; ')}, configured {speed})</li>
        })()}
        {(hw.gpus ?? []).map((g: any) => <li key={g.uuid ?? g.index}>GPU {g.index}: {g.name}{g.vram_mib ? `, ${(g.vram_mib / 1024).toFixed(0)} GB` : ', unified memory'}{g.driver ? `, driver ${g.driver}` : ''}</li>)}
        {host.online && !host.profile?.cloud && hw.agent && !hw.docker && !caps.has('docker') && <li>No Docker. Tests that require a scoring sandbox are unavailable.</li>}
      </ul>
      <div className="host-live">
      <Gauges name={host.name} />
      {admin && host.profile?.cloud && <p><Link to="/settings?tab=cloud">Cloud provider settings and keys</Link></p>}
      {admin && !host.profile?.cloud && <details className="more" onToggle={e => setKeysOpen(e.currentTarget.open)}><summary>Engine API keys</summary>{keysOpen && <EngineKeys hostId={host.id} />}</details>}
      </div>
      <div className="host-foot">
      {admin && <div className="host-manage">
        <strong>Manage</strong>
        <p className="maint-toggle"><label className="inline"><input type="checkbox" role="switch" checked={maint} onChange={async e => {
        const want = e.target.checked
        setMaint(want)
        try { await api(`/api/hosts/${host.id}/profile`, { method: 'PATCH', json: { maintenance: want } }) } catch { setMaint(!want) }
        onChange()
      }} /> <strong>Maintenance mode</strong>: {maint ? 'on. No new jobs start' : 'off'}</label>{maint && host.queued > 0 && <span className="muted"> ({host.queued} queued job{host.queued === 1 ? '' : 's'} waiting{host.running_job ? '; the running one will finish' : ''})</span>}</p>
        {!host.profile?.cloud && <HostDiscovery hostId={host.id} value={host.profile?.probe_listeners} onChange={onChange} />}
        <div className="row">
        {deletedCount !== null && <p className="muted">Host removed. {deletedCount} result{deletedCount === 1 ? '' : 's'} deleted.</p>}
        <button type="button" onClick={() => setRemoving(true)}>Remove</button>
        {uninstallMsg && <p className={uninstallMsg.startsWith('409') ? 'error' : 'muted'}>{uninstallMsg}</p>}
        <button type="button" disabled={!host.online} onClick={() => setUninstalling(true)} title={host.online ? '' : 'Host must be online'}>Uninstall agent</button>
        </div>
      </div>}
      {updateMsg && <p className="error" role="alert">{updateMsg}</p>}
      {!pendingUpdate && lastUpdate && !lastUpdate.ok && <p className="error">Last agent update failed: {lastUpdate.error ?? 'unknown error'} {when(lastUpdate.at)}</p>}
      </div>
      {removing && <ConfirmRemoveDialog host={host} resultsCount={null} onCancel={() => { setRemoving(false); setDeletedCount(null) }} onConfirm={async (deleteResults, count) => {
        try { await api(`/api/hosts/${host.id}${deleteResults ? '?delete_results=true' : ''}`, { method: 'DELETE' }); setDeletedCount(deleteResults ? count : 0); setRemoving(false); onChange() } catch { setRemoving(false) }
      }} />}
      {uninstalling && (
        <div className="overlay" role="dialog" aria-modal="true" aria-labelledby="uninstall-title">
          <div className="panel narrow" role="alertdialog" aria-labelledby="uninstall-title" aria-describedby="uninstall-desc">
            <h2 id="uninstall-title">Uninstall agent on {host.name}?</h2>
            <p id="uninstall-desc">This will stop the agent and delete its own files on that machine. The host record and all its results stay here. Reinstalling requires a fresh download.</p>
            <div className="row">
              <button type="button" onClick={() => setUninstalling(false)}>Cancel</button>
              <button type="button" disabled={uninstalling} onClick={async () => { setUninstalling(false); try { const r = await api<{ message: string }>(`/api/hosts/${host.id}/uninstall`, { method: 'POST' }); setUninstallMsg(r.message) } catch (err: any) { setUninstallMsg(err.message) } }}>Uninstall</button>
            </div>
          </div>
        </div>
      )}
    </article>
  )
}

// An agent built without a version stamp reports "dev"; show its build id (the start of its binary's SHA-256) so builds can be told apart.
function Agent_Version(agent: any): string {
  const v = agent?.version
  const build = typeof agent?.sha256 === 'string' ? agent.sha256.slice(0, 8) : ''
  if (!v) return build || 'n/a'
  return v === 'dev' && build ? `dev (${build})` : v
}

// Lowercase text a host search matches against: name, OS, CPU, board, kernel and GPU names (not the large device catalogue).
function Host_Text(h: any): string {
  const hw = h.hardware ?? {}
  return [h.name, h.os, h.arch, hw.hostname, hw.os_release, hw.kernel, hw.cpu?.model, hw.board?.board_name, ...(hw.gpus ?? []).map((g: any) => g.name)].filter(Boolean).join(' ').toLowerCase()
}

export default function Hosts() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const [selected, setSelected] = useState<string | null>(id ?? null)
  useEffect(() => setSelected(id ?? null), [id])
  const closeDetails = () => { setSelected(null); if (id) navigate('/hosts', { replace: true }) }
  const admin = useCan('admin')
  const { data, error, reload } = useFetch<Host[]>('/api/hosts')
  const [name, setName] = useState('')
  const [pendingTokens, setPendingTokens] = useState<Record<string, string>>({})
  const [addMessage, setAddMessage] = useState('')
  const [problem, setProblem] = useState('')
  const [filter, setFilter] = useState('')
  const newCardRef = useRef<HTMLDivElement>(null)
  useLiveRefresh(['host.online', 'host.offline', 'host.outage', 'host.added', 'host.updated', 'host.update.pending', 'host.update.failed', 'job.started', 'job.finished', 'job.queued'], () => { void reload() })
  useEffect(() => {
    setPendingTokens(prev => {
      const kept = { ...prev }
      for (const id of Object.keys(kept)) {
        if (!(data ?? []).some(h => h.id === id)) delete kept[id]
      }
      return kept
    })
  }, [data])
  return (
    <section>
      <h1>Hardware</h1>
      {admin && <form className="panel narrow add-host" onSubmit={async e => {
        e.preventDefault(); setProblem('')
        try { const r = await api('/api/hosts', { method: 'POST', json: { name } }); setPendingTokens(prev => ({ ...prev, [r.id]: r.token })); setName(''); setAddMessage(`Added ${r.name}. Its token is shown in its card below.`); void reload(); setTimeout(() => newCardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 100) } catch (err: any) { setProblem(err.message) }
      }}>
        <h2>Add a host</h2>
        <label>Name<input value={name} onChange={e => setName(e.target.value)} required /></label>
        <button type="submit">Add host</button>
        {problem && <p className="error" role="alert">{problem}</p>}
        {addMessage && <p className="muted">{addMessage}</p>}
      </form>}
      <label className="host-search">Search<input type="search" value={filter} onChange={e => setFilter(e.target.value)} placeholder="name, OS, CPU or GPU" /></label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="hosts-rows" ref={newCardRef}>{(data ?? []).filter(h => Host_Text(h).includes(filter.trim().toLowerCase())).map(h => <HostCard key={h.id} host={h} onInspect={() => setSelected(h.id)} onChange={() => void reload()} pendingToken={pendingTokens[h.id]} />)}</div>
      {(data ?? []).length > 0 && filter.trim() !== '' && !(data ?? []).some(h => Host_Text(h).includes(filter.trim().toLowerCase())) && <p className="muted">No hosts match "{filter.trim()}".</p>}
      {(data ?? []).length === 0 && !error && <p>No hosts yet. Add one, then install the agent on the machine with the token.</p>}
      {selected && <HostDetail key={selected} id={selected} onClose={closeDetails} />}
      <p className="muted">Outage length shown elsewhere uses {duration(45)} of grace before a drop counts as an outage.</p>
    </section>
  )
}
