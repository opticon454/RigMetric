import { useEffect, useRef, useState } from 'react'
import { api, QUALITY_SETS, type Host } from '../api'
import { useCan } from '../auth'
import HostRecovery from '../components/HostRecovery'
import { useFetch } from '../hooks'
import { when, Format_OSRelease } from '../format'
import { useLiveRefresh } from '../live'

// Profiles that share one engine and endpoint (one llama-swap serving many models) show as a single row until expanded.
function EngineTable({ engines, hostName }: { engines: any[]; hostName: string }) {
  const [all, setAll] = useState(false)
  const rows = engines.map((e: any) => typeof e === 'string' ? { name: e } : { ...e, admin_url: Admin_Url(e, hostName), status: e.unavailable_reason ?? e.status?.replaceAll('_', ' ') ?? 'configured', sources: e.sources?.join(', ') })
  const groups = new Map<string, any[]>()
  for (const r of rows) {
    const key = r.base_url && r.engine ? `${r.engine}|${r.base_url}` : `${groups.size}|${r.name}`
    groups.set(key, [...(groups.get(key) ?? []), r])
  }
  const grouped = [...groups.values()].map(g => g.length < 2 ? g[0] : { ...g[0], name: `${g[0].engine} (${g.length} profiles)`, model: g.map(r => r.model).filter(Boolean).join(', '), status: [...new Set(g.map(r => r.status))].join(', ') })
  const many = grouped.length < rows.length
  return (
    <>
      {many && <button type="button" onClick={() => setAll(!all)}>{all ? 'Group profiles' : `Show all ${rows.length} profiles`}</button>}
      <Table columns={[{ key: 'name', label: 'Name' }, { key: 'engine', label: 'Engine' }, { key: 'status', label: 'Status' }, { key: 'sources', label: 'Sources' }, { key: 'base_url', label: 'Endpoint' }, { key: 'admin_url', label: 'Admin portal', link: true }, { key: 'model', label: 'Model' }]}
        rows={all ? rows : grouped} />
    </>
  )
}

function Format_Value(value: unknown): string {
  if (value == null || value === '') return 'Not reported'
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="card"><h2>{title}</h2>{children}</section>
}

function Table({ columns, rows }: { columns: { key: string; label: string; link?: boolean }[]; rows: Record<string, any>[] }) {
  if (rows.length === 0) return null
  return (
    <div className="scroll"><table>
      <thead><tr>{columns.map(c => <th key={c.key}>{c.label}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i}>{columns.map(c => <td key={c.key}>{c.link && r[c.key] ? <a href={r[c.key]} target="_blank" rel="noreferrer">{r[c.key]}</a> : Format_Value(r[c.key])}</td>)}</tr>)}</tbody>
    </table></div>
  )
}

/** The engine's own web page: an explicit admin_url from the agent, else the root of its endpoint; a loopback address becomes the host's name so the link works from this browser. */
function Admin_Url(e: any, hostName: string): string {
  try {
    const u = new URL(e.admin_url || e.base_url)
    if (['127.0.0.1', 'localhost', '[::1]'].includes(u.hostname)) u.hostname = hostName
    return e.admin_url ? u.href : u.origin + '/'
  } catch { return '' }
}

function Field({ label, value }: { label: string; value: any }) {
  if (value == null || value === '') return null
  return <p><strong>{label}:</strong> {Format_Value(value)}</p>
}

function DetailsList({ title, items }: { title: string; items: { label: string; value: any }[] }) {
  const filtered = items.filter(i => i.value != null && i.value !== '')
  if (filtered.length === 0) return null
  return (
    <section className="card">
      <h2>{title}</h2>
      <dl>
        {filtered.map(i => <div key={i.label}><dt>{i.label}</dt><dd>{typeof i.value === 'object' ? JSON.stringify(i.value) : String(i.value)}</dd></div>)}
      </dl>
    </section>
  )
}

function RawJson({ data }: { data: any }) {
  const [open, setOpen] = useState(false)
  return (
    <details className="card" onToggle={e => setOpen(e.currentTarget.open)}>
      <summary>Raw JSON details</summary>
      {open && <pre><code>{JSON.stringify(data, null, 2)}</code></pre>}
    </details>
  )
}

export default function HostDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const { data, error, loading, reload } = useFetch<Host[]>('/api/hosts')
  const host = data?.find(h => h.id === id)
  useLiveRefresh(['host.online', 'host.offline', 'host.updated', 'host.added'], () => { void reload() })

  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const modal = dialog.current!
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    modal.showModal()
    return () => {
      modal.close()
      document.body.style.overflow = overflow
      if (opener?.isConnected) opener.focus()
    }
  }, [])

  return (
    <dialog ref={dialog} className="host-dialog" aria-labelledby="host-dialog-title"
      onCancel={e => { e.preventDefault(); onClose() }}
      onKeyDown={e => {
        if (e.key !== 'Tab') return
        const controls = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])'))
          .filter(el => el.getClientRects().length > 0)
        const first = controls[0], last = controls[controls.length - 1]
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus() }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus() }
      }}>
      <div className="host-dialog-header">
        <h1 id="host-dialog-title">{host?.name ?? 'Hardware details'}</h1>
        <button type="button" autoFocus onClick={onClose}>Close</button>
      </div>
      <div className="host-dialog-content">
        {error ? <div role="alert"><p className="error">{error}</p><button type="button" onClick={() => void reload()}>Retry</button></div>
          : loading && !data ? <p role="status">Loading hardware details…</p>
          : !host ? <p role="status">This host was not found. It may have been removed.</p>
          : <HostHardware host={host} onSaved={() => void reload()} />}
      </div>
    </dialog>
  )
}

type ReferenceConfig = { engine: string; sets: string[]; size: number }
type ReferenceDetails = {
  reference: ReferenceConfig | null
  reference_state: { status: 'passed' | 'checking' | 'held'; reason?: string; checked_at?: string; job_id?: string } | null
}

function HostReference({ host }: { host: Host }) {
  const path = `/api/hosts/${host.id}/reference`
  const { data, error, reload } = useFetch<ReferenceDetails>(path)
  const [draft, setDraft] = useState<ReferenceConfig | null>(null)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState('')
  useLiveRefresh(['host.updated'], () => { void reload() })

  const engines: string[] = (Array.isArray(host.hardware?.agent?.engines) ? host.hardware.agent.engines : [])
    .filter((engine: any) => engine?.name && engine.configured !== false)
    .map((engine: any) => String(engine.name))
  const saved = data?.reference
  const config = draft ?? saved ?? { engine: '', sets: ['reasoning', 'instructions'], size: 100 }
  const state = data?.reference_state
  const checking = state?.status === 'checking'
  const valid = engines.includes(config.engine) && config.sets.length > 0 && Number.isInteger(config.size) && config.size >= 1 && config.size <= 500

  async function Save_Reference(action: 'save' | 'disable' | 'check' | 'accept') {
    setBusy(true)
    setActionError('')
    try {
      if (action === 'save' || action === 'disable') {
        await api(path, { method: 'PUT', json: { reference: action === 'save' ? config : null } })
        setDraft(null)
      } else {
        await api(`${path}/${action}`, { method: 'POST' })
      }
      await reload()
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return <Section title="Reference check">
    {error && <p className="error" role="alert">{error}</p>}
    {!data && !error && <p role="status">Loading reference check…</p>}
    {data && <>
      <Field label="Status" value={state ? { passed: 'Passed', checking: 'Checking', held: 'Held' }[state.status] : 'Off'} />
      <Field label="Reason" value={state?.reason} />
      <Field label="Last check" value={state?.checked_at ? when(state.checked_at) : undefined} />
      <form onSubmit={event => { event.preventDefault(); void Save_Reference('save') }}>
        <fieldset disabled={busy}>
          <legend>Reference model and tests</legend>
          <label>Engine profile <select required value={config.engine} onChange={event => setDraft({ ...config, engine: event.target.value })}>
            <option value="">Choose an engine profile</option>
            {config.engine && !engines.includes(config.engine) && <option value={config.engine}>{config.engine} (unavailable)</option>}
            {engines.map(name => <option key={name} value={name}>{name}</option>)}
          </select></label>
          {Object.entries(QUALITY_SETS).map(([name, title]) => {
            return <label key={name}><input type="checkbox" checked={config.sets.includes(name)} onChange={event => {
              setDraft({ ...config, sets: event.target.checked ? [...config.sets, name] : config.sets.filter(set => set !== name) })
            }} /> {title}</label>
          })}
          <label>Questions per set <input type="number" min={1} max={500} required value={Number.isNaN(config.size) ? '' : config.size}
            onChange={event => setDraft({ ...config, size: event.target.valueAsNumber })} /></label>
          <div className="row">
            <button type="submit" disabled={!valid}>Save reference settings</button>
            <button type="button" disabled={!saved || checking} onClick={() => void Save_Reference('check')}>Run check now</button>
            <button type="button" disabled={!saved || checking || !state?.job_id} onClick={() => void Save_Reference('accept')}>Accept as baseline</button>
            {saved && <button type="button" onClick={() => void Save_Reference('disable')}>Turn off</button>}
          </div>
        </fieldset>
      </form>
    </>}
    {actionError && <p className="error" role="alert">{actionError}</p>}
  </Section>
}

function HostHardware({ host, onSaved }: { host: Host; onSaved: () => void }) {
  const admin = useCan('admin')
  const hw = host.hardware ?? {}
  const agent = hw.agent ?? {}
  const cpu = hw.cpu ?? {}
  const board = hw.board ?? {}
  const gpus = hw.gpus ?? []
  const catalog = hw.catalog ?? {}
  const osRelease = Format_OSRelease(hw.os_release)
  const dimms = hw.dimms ?? []

  const knownKeys = new Set(['hostname', 'os', 'arch', 'cpu', 'memory_total_kib', 'dimms', 'board', 'gpus', 'agent', 'catalog', 'os_release', 'docker'])
  const otherEntries = Object.entries(hw).filter(([k]) => !knownKeys.has(k))

  return (
    <section>
      <Section title="Overview">
        <Field label="Name" value={host.name} />
        {host.profile?.cloud && <p className="notice-box">Cloud agent: tests measure the network and provider load. No GPU is measured.</p>}
        <Field label="Status" value={host.online ? 'Online' : 'Offline'} />
        <Field label="OS" value={host.os} />
        <Field label="Architecture" value={host.arch} />
        <Field label="Last seen" value={host.last_seen ? when(host.last_seen) : 'Not reported'} />
        <Field label="Agent version" value={agent.version ?? 'Not reported'} />
        <Field label="Capabilities" value={(agent.capabilities ?? []).length > 0 ? (agent.capabilities as string[]).join(', ') : 'Not reported'} />
      </Section>

      {admin && <HostReference key={host.id} host={host} />}
      {admin && <HostRecovery host={host} onSaved={onSaved} />}

      <Section title="CPU">
        <Field label="Model" value={cpu.model} />
        <Field label="Vendor" value={cpu.vendor} />
        <Field label="Family" value={cpu.family} />
        <Field label="Model name" value={cpu.model_name} />
        <Field label="Cores" value={cpu.cores} />
        <Field label="Threads" value={cpu.threads} />
        <Field label="Caches" value={cpu.caches} />
        {Object.entries(cpu).length === 0 && <p>Not reported</p>}
      </Section>

      <Section title="Memory">
        <p><strong>Total:</strong> {hw.memory_total_kib ? `${(hw.memory_total_kib / 1048576).toFixed(1)} GB` : 'Not reported'}</p>
        {dimms.length > 0 && (
          <Table
            columns={[
              { key: 'slot', label: 'Slot' },
              { key: 'size', label: 'Size' },
              { key: 'manufacturer', label: 'Manufacturer' },
              { key: 'part_number', label: 'Part number' },
              { key: 'configured_speed_mhz', label: 'Configured speed' },
              { key: 'rated_speed_mhz', label: 'Rated speed' },
            ]}
            rows={dimms.map((d: any) => ({
              slot: d.slot ?? 'Not reported',
              size: typeof d.size_mib === 'number' ? `${d.size_mib} MiB` : d.size,
              manufacturer: d.manufacturer ?? 'Not reported',
              part_number: d.part_number ?? 'Not reported',
              configured_speed_mhz: typeof d.configured_speed_mhz === 'number' ? `${d.configured_speed_mhz} MT/s` : d.configured_speed,
              rated_speed_mhz: typeof d.rated_speed_mhz === 'number' ? `${d.rated_speed_mhz} MT/s` : d.rated_speed,
            }))}
          />
        )}
        {dimms.length === 0 && !hw.memory_total_kib && <p>Not reported</p>}
      </Section>

      <Section title="Board">
        <Field label="System vendor" value={board.system_vendor} />
        <Field label="Board vendor" value={board.board_vendor} />
        <Field label="Product name" value={board.product_name} />
        <Field label="Board name" value={board.board_name} />
        <Field label="Serial number" value={board.serial_number} />
        <Field label="Asset tag" value={board.asset_tag} />
        {Object.entries(board).length === 0 && <p>Not reported</p>}
      </Section>

      {gpus.length > 0 && (
        <Section title="GPUs">
          {gpus.map((g: any, i: number) => (
            <div key={g.uuid ?? i} style={{ marginBottom: 16 }}>
              <h3>GPU {g.index ?? i}</h3>
              <Table
                columns={[
                  { key: 'uuid', label: 'UUID' },
                  { key: 'name', label: 'Name' },
                  { key: 'driver', label: 'Driver' },
                  { key: 'vbios', label: 'VBIOS' },
                  { key: 'pci_bus', label: 'PCI bus' },
                  { key: 'pcie_gen', label: 'PCIe gen' },
                  { key: 'pcie_width', label: 'PCIe width' },
                  { key: 'power_limit_w', label: 'Power limit' },
                  { key: 'vram_mib', label: 'VRAM' },
                  { key: 'unified_memory', label: 'Unified memory' },
                ]}
                rows={[{
                  uuid: g.uuid ?? 'Not reported',
                  name: g.name ?? 'Not reported',
                  driver: g.driver ?? 'Not reported',
                  vbios: g.vbios ?? 'Not reported',
                  pci_bus: g.pci_bus ?? 'Not reported',
                  pcie_gen: g.pcie_gen ?? 'Not reported',
                  pcie_width: g.pcie_width ?? 'Not reported',
                  power_limit_w: g.power_limit_w != null ? `${g.power_limit_w} W` : 'Not reported',
                  vram_mib: g.vram_mib != null ? `${(g.vram_mib / 1024).toFixed(0)} GB` : 'Not reported',
                  unified_memory: g.unified_memory ? 'Yes' : 'No',
                }]}
              />
            </div>
          ))}
        </Section>
      )}

      <Section title="Operating system">
        <Field label="Kernel" value={hw.kernel} />
        <Field label="OS release" value={osRelease || 'Not reported'} />
        <Field label="Hostname" value={hw.hostname} />
      </Section>

      {agent.engines && (Array.isArray(agent.engines) ? agent.engines : Object.keys(agent.engines)).length > 0 && (
        <Section title="Engines">
          {Array.isArray(agent.engines)
            ? <EngineTable engines={agent.engines} hostName={host.name} />
            : Object.entries(agent.engines as Record<string, any>).map(([k, v]) => <p key={k}>{k}: {Format_Value(v)}</p>)
          }
        </Section>
      )}

      {(catalog.models || catalog.endpoints || catalog.containers) && (
        <Section title="Discovery">
          {catalog.models && <p><strong>Models:</strong> {Array.isArray(catalog.models) ? catalog.models.map((m: any) => typeof m === 'string' ? m : m.name).join(', ') : JSON.stringify(catalog.models)}</p>}
          {catalog.endpoints && <p><strong>Endpoints:</strong> {Array.isArray(catalog.endpoints) ? catalog.endpoints.map((e: any) => typeof e === 'string' ? e : e.base_url).join(', ') : JSON.stringify(catalog.endpoints)}</p>}
          {catalog.containers && <p><strong>Containers:</strong> {Array.isArray(catalog.containers) ? catalog.containers.map((c: any) => typeof c === 'string' ? c : `${c.name} (${c.status ?? c.state ?? 'discovered'})`).join(', ') : JSON.stringify(catalog.containers)}</p>}
        </Section>
      )}

      {otherEntries.length > 0 && (
        <DetailsList
          title="Other details"
          items={otherEntries.map(([k, v]) => ({ label: k, value: v }))}
        />
      )}

      <Field label="Docker" value={hw.docker ? 'Yes' : undefined} />

      <RawJson data={host} />
    </section>
  )
}
