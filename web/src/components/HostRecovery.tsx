import { useEffect, useState } from 'react'
import { api, type Host } from '../api'
import { useCan } from '../auth'

export interface PowerSettings { enabled: boolean; dry_run: boolean; entity: string; off_seconds: number }
export interface ProbeSettings { host: string; port: number; timeout_seconds?: number; expect?: string }
export interface WatchdogSettings { down_minutes: number; recover_minutes: number; max_cycles_6h: number; probe: ProbeSettings | null; allow_agent_only: boolean }
export interface RecoverySettings {
  home_assistant: { url: string; notify: string; token_present: boolean }
  power: PowerSettings
  watchdog: WatchdogSettings
  connection_warning?: string | null
  legacy_connection?: boolean
}
interface Choices { switches: { entity_id: string; name: string }[]; notifications: { service: string; name: string }[] }
type Values = Record<string, any>
const powerDefaults: PowerSettings = { enabled: false, dry_run: true, entity: '', off_seconds: 10 }
const watchdogDefaults: WatchdogSettings = { down_minutes: 5, recover_minutes: 10, max_cycles_6h: 3, probe: null, allow_agent_only: false }
const own = (values: Values, key: string) => Object.prototype.hasOwnProperty.call(values, key)

function Setting({ label, inherited, onInherit, children }: { label: string; inherited?: boolean; onInherit?: (value: boolean) => void; children: React.ReactNode }) {
  return <div className="field">
    {onInherit && <label><input type="checkbox" checked={inherited} onChange={e => onInherit(e.target.checked)} /> Use global setting: {label}</label>}
    <fieldset disabled={inherited} style={{ border: 0, padding: 0, margin: 0 }}>{children}</fieldset>
  </div>
}

function EntityField({ id, label, value, onChange, choices, help }: { id: string; label: string; value: string; onChange: (value: string) => void; choices: { value: string; name: string }[]; help: string }) {
  return <>
    <label htmlFor={id}>{label}</label>
    <input id={id} list={`${id}-choices`} value={value} onChange={e => onChange(e.target.value)} />
    <datalist id={`${id}-choices`}>{choices.map(c => <option key={c.value} value={c.value}>{c.name}</option>)}</datalist>
    <p className="muted help">{help}</p>
  </>
}

function RecoveryFields({ prefix, power, watchdog, onPower, onWatchdog, overrides, onInherit, choices }: {
  prefix: string; power: PowerSettings; watchdog: WatchdogSettings
  onPower: (key: string, value: any) => void; onWatchdog: (key: string, value: any) => void
  overrides?: { power: Values; watchdog: Values }; onInherit?: (group: 'power' | 'watchdog', key: string, inherit: boolean) => void; choices: Choices
}) {
  const setting = (group: 'power' | 'watchdog', key: string, label: string, children: React.ReactNode) => <Setting key={key} label={label}
    inherited={overrides ? !own(overrides[group], key) : undefined}
    onInherit={onInherit ? value => onInherit(group, key, value) : undefined}>{children}</Setting>
  const checkbox = (group: 'power' | 'watchdog', key: string, label: string, checked: boolean, help: string) => setting(group, key, label,
    <><label><input type="checkbox" checked={checked} onChange={e => (group === 'power' ? onPower : onWatchdog)(key, e.target.checked)} /> {label}</label><p className="muted help">{help}</p></>)
  const number = (group: 'power' | 'watchdog', key: string, label: string, value: number, help: string) => setting(group, key, label,
    <><label htmlFor={`${prefix}-${key}`}>{label}</label><input id={`${prefix}-${key}`} type="number" min={1} step={key === 'max_cycles_6h' ? 1 : 'any'} required value={Number.isFinite(value) ? value : ''}
      onChange={e => (group === 'power' ? onPower : onWatchdog)(key, e.target.valueAsNumber)} /><p className="muted help">{help}</p></>)
  const probe = watchdog.probe
  const setProbe = (key: keyof ProbeSettings, value: string | number) => onWatchdog('probe', { host: '', port: 22, ...probe, [key]: value })
  return <>
    <fieldset><legend>Power recovery</legend>
      {checkbox('power', 'enabled', 'Automatic power recovery', power.enabled, 'Allow the watchdog to restart a machine through its Home Assistant power switch. Saving settings never switches power.')}
      {checkbox('power', 'dry_run', 'Dry run', power.dry_run, 'Record recovery attempts without switching power. Keep this enabled while checking your configuration.')}
      {setting('power', 'entity', 'Home Assistant power switch', <EntityField id={`${prefix}-entity`} label="Home Assistant power switch" value={power.entity} onChange={v => onPower('entity', v)}
        choices={choices.switches.map(c => ({ value: c.entity_id, name: c.name }))} help="Choose a loaded switch or enter its entity ID, for example switch.server_power. Leave blank when no switch is assigned." />)}
      {number('power', 'off_seconds', 'Power-off duration (seconds)', power.off_seconds, 'How long to leave the switch off before restoring power.')}
    </fieldset>
    <fieldset><legend>Watchdog</legend>
      {number('watchdog', 'down_minutes', 'Recovery delay (minutes)', watchdog.down_minutes, 'Wait this long after the machine stops reporting before attempting recovery.')}
      {number('watchdog', 'recover_minutes', 'Time between attempts (minutes)', watchdog.recover_minutes, 'Minimum time between recovery attempts for the same machine.')}
      {number('watchdog', 'max_cycles_6h', 'Maximum attempts in six hours', watchdog.max_cycles_6h, 'Stop trying once this limit is reached.')}
      {setting('watchdog', 'probe', 'Independent failure check', <>
        <label><input type="checkbox" checked={probe !== null} onChange={e => onWatchdog('probe', e.target.checked ? { host: '', port: 22, timeout_seconds: 5, expect: '' } : null)} /> Check the machine independently</label>
        <p className="muted help">Confirm that the machine itself is unreachable before restarting it. A failed agent alone does not prove the machine is down.</p>
        {probe && <>
          <label htmlFor={`${prefix}-probe-host`}>Failure check address</label><input id={`${prefix}-probe-host`} value={probe.host} required onChange={e => setProbe('host', e.target.value)} />
          <label htmlFor={`${prefix}-probe-port`}>Failure check port</label><input id={`${prefix}-probe-port`} type="number" min={1} max={65535} step={1} required value={Number.isFinite(probe.port) ? probe.port : ''} onChange={e => setProbe('port', e.target.valueAsNumber)} />
          <label htmlFor={`${prefix}-probe-expect`}>Expected reply prefix (optional)</label><input id={`${prefix}-probe-expect`} value={probe.expect ?? ''} onChange={e => setProbe('expect', e.target.value)} />
          <p className="muted help">For an SSH check, use port 22 and optionally SSH- as the expected reply prefix.</p>
        </>}
      </>)}
      {checkbox('watchdog', 'allow_agent_only', 'Allow recovery without an independent check', watchdog.allow_agent_only, 'This can restart a working machine when only its agent has failed. Leave off unless you intend this behaviour.')}
    </fieldset>
  </>
}

function Validate(power: PowerSettings, watchdog: WatchdogSettings): string | null {
  for (const [label, value] of Object.entries({ 'Power-off duration': power.off_seconds, 'Recovery delay': watchdog.down_minutes, 'Time between attempts': watchdog.recover_minutes, 'Maximum attempts': watchdog.max_cycles_6h })) {
    if (!Number.isFinite(value) || value <= 0) return `${label} must be a positive number.`
  }
  if (!Number.isInteger(watchdog.max_cycles_6h)) return 'Maximum attempts must be a positive whole number.'
  const p = watchdog.probe
  if (p && (!p.host.trim() || !Number.isInteger(p.port) || p.port < 1 || p.port > 65535)) return 'Enter a failure check address and a port between 1 and 65535.'
  return null
}

function LoadChoices({ onLoaded }: { onLoaded: (choices: Choices) => void }) {
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  return <div className="field"><button type="button" disabled={busy} onClick={async () => {
    setBusy(true); setMessage('')
    try { const data = await api<Choices>('/api/settings/recovery/options'); onLoaded(data); setMessage('Home Assistant switches and notification destinations loaded.') }
    catch (e: any) { setMessage(`Could not load Home Assistant choices: ${e.message}. You can enter an entity ID or notification service directly.`) }
    finally { setBusy(false) }
  }}>{busy ? 'Loading Home Assistant choices…' : 'Load Home Assistant choices'}</button>{message && <p role="status">{message}</p>}</div>
}

export function GlobalRecovery() {
  const [settings, setSettings] = useState<RecoverySettings | null>(null)
  const [token, setToken] = useState('')
  const [clearToken, setClearToken] = useState(false)
  const [choices, setChoices] = useState<Choices>({ switches: [], notifications: [] })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState('')
  useEffect(() => { let active = true; api<RecoverySettings>('/api/settings/recovery').then(data => { if (active) setSettings(data) }).catch((e: any) => { if (active) setError(e.message) }); return () => { active = false } }, [])
  if (!settings) return error ? <p className="error" role="alert">Could not load recovery settings: {error}</p> : <p role="status">Loading recovery settings…</p>
  const update = (group: 'power' | 'watchdog', key: string, value: any) => setSettings(s => s && ({ ...s, [group]: { ...s[group], [key]: value } }))
  return <form className="card recovery-form" onSubmit={async e => {
    e.preventDefault(); setError(''); setSaved('')
    const problem = Validate(settings.power, settings.watchdog)
    if (problem) { setError(problem); return }
    if (settings.home_assistant.url && !/^https?:\/\//i.test(settings.home_assistant.url)) { setError('Home Assistant address must start with http:// or https://.'); return }
    setBusy(true)
    try {
      const data = await api<RecoverySettings>('/api/settings/recovery', { method: 'PUT', json: {
        home_assistant: { url: settings.home_assistant.url, notify: settings.home_assistant.notify, ...(token ? { token } : {}), ...(clearToken ? { clear_token: true } : {}) },
        power: settings.power, watchdog: settings.watchdog,
      } })
      setSettings(data); setToken(''); setClearToken(false); setSaved('Global recovery settings saved.')
    } catch (err: any) { setError(err.message) }
    finally { setBusy(false) }
  }}>
    <h2>Global recovery settings</h2>
    <p>Set the Home Assistant connection once for the whole app. These recovery defaults apply to every machine unless you customise it in its hardware popup.</p>
    {settings.connection_warning && <p className="notice-box" role="status">{settings.connection_warning}</p>}
    <fieldset disabled={busy}><legend>Home Assistant</legend>
      <label htmlFor="ha-address">Home Assistant address</label><input id="ha-address" type="url" value={settings.home_assistant.url} placeholder="http://homeassistant:8123" onChange={e => setSettings({ ...settings, home_assistant: { ...settings.home_assistant, url: e.target.value } })} />
      <label htmlFor="ha-token">Home Assistant access token</label><input id="ha-token" type="password" autoComplete="new-password" value={token} disabled={clearToken} onChange={e => setToken(e.target.value)} />
      <p className="muted help">Paste a long-lived access token from your Home Assistant profile. It is saved securely on the server and never shown again. Leave blank to keep the saved token.</p>
      <p role="status">{settings.home_assistant.token_present ? 'A Home Assistant token is saved.' : 'No Home Assistant token is saved.'}</p>
      {settings.home_assistant.token_present && <label><input type="checkbox" checked={clearToken} onChange={e => { setClearToken(e.target.checked); if (e.target.checked) setToken('') }} /> Remove the saved Home Assistant token</label>}
      <EntityField id="ha-notify" label="Recovery notifications" value={settings.home_assistant.notify} onChange={notify => setSettings({ ...settings, home_assistant: { ...settings.home_assistant, notify } })}
        choices={choices.notifications.map(c => ({ value: c.service, name: c.name }))} help="Where Home Assistant sends recovery alerts, for example notify.mobile_app_my_phone. Load choices to see available destinations, or leave blank to disable notifications." />
      <LoadChoices onLoaded={setChoices} />
    </fieldset>
    <fieldset disabled={busy}><legend>Defaults for every machine</legend><RecoveryFields prefix="global" power={settings.power} watchdog={settings.watchdog} onPower={(k, v) => update('power', k, v)} onWatchdog={(k, v) => update('watchdog', k, v)} choices={choices} /></fieldset>
    <button type="submit" disabled={busy}>{busy ? 'Saving…' : 'Save global recovery settings'}</button>
    {saved && <p role="status" className="notice-box">{saved}</p>}{error && <p role="alert" className="error">{error}</p>}
  </form>
}

export default function HostRecovery({ host, onSaved }: { host: Host; onSaved: () => void }) {
  const admin = useCan('admin')
  const [defaults, setDefaults] = useState<RecoverySettings | null>(null)
  const [overrides, setOverrides] = useState<{ power: Values; watchdog: Values }>({ power: {}, watchdog: {} })
  const [choices, setChoices] = useState<Choices>({ switches: [], notifications: [] })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState('')
  useEffect(() => {
    if (!admin) return
    let active = true
    const power = { ...host.profile?.power }
    delete power.url; delete power.token_secret; delete power.notify
    const watchdog = { ...host.profile?.watchdog }
    if (typeof watchdog.probe === 'string') {
      const match = /^(.*):(\d+)$/.exec(watchdog.probe)
      watchdog.probe = watchdog.probe ? { host: match ? match[1].replace(/^\[|\]$/g, '') : watchdog.probe, port: match ? Number(match[2]) : 22 } : null
    }
    setOverrides({ power, watchdog }); setDefaults(null); setError(''); setSaved('')
    api<RecoverySettings>('/api/settings/recovery').then(data => {
      if (!active) return
      if (data.legacy_connection && power.enabled && !own(power, 'dry_run') && host.effective_recovery?.power.dry_run === false) {
        setOverrides(o => ({ ...o, power: { ...o.power, dry_run: false } }))
      }
      setDefaults(data)
    }).catch((e: any) => { if (active) setError(e.message) })
    return () => { active = false }
    // Changes to live telemetry must not replace edits in progress.
  }, [host.id, admin])
  if (!admin) return null
  if (!defaults) return <section className="card"><h2>Recovery settings</h2>{error ? <p role="alert" className="error">Could not load recovery settings: {error}</p> : <p role="status">Loading recovery settings…</p>}</section>
  const power = { ...powerDefaults, ...defaults.power, ...overrides.power }
  const watchdog = { ...watchdogDefaults, ...defaults.watchdog, ...overrides.watchdog }
  const update = (group: 'power' | 'watchdog', key: string, value: any) => { setOverrides(o => ({ ...o, [group]: { ...o[group], [key]: value } })); setSaved('') }
  return <form className="card recovery-form" onSubmit={async e => {
    e.preventDefault(); setError(''); setSaved('')
    const problem = Validate(power, watchdog)
    if (problem) { setError(problem); return }
    setBusy(true)
    try { await api(`/api/hosts/${host.id}/profile`, { method: 'PATCH', json: overrides }); setSaved('Machine recovery settings saved.'); onSaved() }
    catch (err: any) { setError(err.message) }
    finally { setBusy(false) }
  }}>
    <h2>Recovery settings</h2>
    <p>Customise this machine or use the global settings. Home Assistant connects through the app-wide address and token in Settings.</p>
    <LoadChoices onLoaded={setChoices} />
    <fieldset disabled={busy}><legend>Machine overrides</legend><RecoveryFields prefix={`host-${host.id}`} power={power} watchdog={watchdog} overrides={overrides}
      onPower={(k, v) => update('power', k, v)} onWatchdog={(k, v) => update('watchdog', k, v)} choices={choices}
      onInherit={(group, key, inherit) => {
        setOverrides(o => { const values = { ...o[group] }; if (inherit) delete values[key]; else { const effective: Values = group === 'power' ? power : watchdog; values[key] = effective[key] }; return { ...o, [group]: values } }); setSaved('')
      }} /></fieldset>
    <div className="row"><button type="submit" disabled={busy}>{busy ? 'Saving…' : 'Save machine recovery settings'}</button><button type="button" disabled={busy} onClick={() => { setOverrides({ power: Object.fromEntries(Object.entries(overrides.power).filter(([k]) => k.startsWith('selftest_'))), watchdog: {} }); setSaved('') }}>Use all global recovery settings</button></div>
    {saved && <p role="status" className="notice-box">{saved}</p>}{error && <p role="alert" className="error">{error}</p>}
  </form>
}
