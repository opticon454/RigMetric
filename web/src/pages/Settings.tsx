import Set_Discord from '../components/Set-Discord'
import { useState, useEffect } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api } from '../api'
import { useCan, useMe } from '../auth'
import AccessSettings from '../components/AccessSettings'
import CloudProviders from '../components/CloudProviders'
import { GlobalRecovery } from '../components/HostRecovery'
import { GlobalDiscovery } from '../components/DiscoverySettings'
import TestTemplates from '../components/TestTemplates'

type Tab = 'watchdog' | 'ai' | 'access' | 'cloud' | 'templates'

interface AiForm {
  enabled: boolean
  base_url: string
  model: string
  api_key_secret: string   // only a replacement typed now; the saved reference is never loaded back
  key_present: boolean
  system_note: string
  max_steps: number
  max_mode: string
}

interface AiSettingsBody {
  enabled?: boolean
  base_url?: string
  model?: string
  system_note?: string
  max_steps?: number
  max_mode?: string
}

interface AiSettingsResponse {
  settings: AiSettingsBody
  key_present: boolean
}

const permissionModes = [
  { value: 'read_only', label: 'Read only', desc: 'Answers questions only. Cannot change anything.' },
  { value: 'plan', label: 'Plan', desc: 'Can write a plan of changes but cannot act.' },
  { value: 'manual', label: 'Manual', desc: 'Proposes changes; each one needs a Confirm click.' },
  { value: 'accept_edits', label: 'Accept edits', desc: 'Also auto-applies reversible low-risk edits (enable or disable a schedule, end maintenance); everything else asks.' },
  { value: 'auto', label: 'Auto', desc: 'Also queues short runs on idle hosts by itself; high-impact actions still ask. Capped at 10 automatic actions per person per hour.' },
  { value: 'bypass', label: 'Bypass', desc: 'Never asks. Every action runs at once with the chatting person\'s permissions. Use with great care.' },
] as const

const permissionDescriptions: Record<string, string> = {}
for (const m of permissionModes) permissionDescriptions[m.value] = m.desc

const defaultAi: AiForm = { enabled: false, base_url: '', model: '', api_key_secret: '', key_present: false, system_note: '', max_steps: 5, max_mode: 'read_only' }

function FieldLabel({ id, children }: { id: string; children: React.ReactNode }) {
  return <label htmlFor={id}>{children}</label>
}

function TextField({ id, label, value, onChange, help, type = 'text', required }: { id: string; label: string; value: string; onChange: (v: string) => void; help?: string; type?: string; required?: boolean }) {
  return (
    <div className="field">
      <FieldLabel id={id}>{label}{required && ' *'}</FieldLabel>
      <input id={id} type={type} value={value} onChange={e => onChange(e.target.value)} required={required} />
      {help && <p className="muted help">{help}</p>}
    </div>
  )
}

function NumberField({ id, label, value, onChange, help, min }: { id: string; label: string; value: number; onChange: (v: number) => void; help?: string; min?: number }) {
  return (
    <div className="field">
      <FieldLabel id={id}>{label}</FieldLabel>
      <input id={id} type="number" value={value} onChange={e => onChange(parseFloat(e.target.value) || 0)} min={min} />
      {help && <p className="muted help">{help}</p>}
    </div>
  )
}

function CheckboxField({ id, label, checked, onChange, help }: { id: string; label: string; checked: boolean; onChange: (v: boolean) => void; help?: string }) {
  return (
    <div className="field">
      <label htmlFor={id}>
        <input id={id} type="checkbox" checked={checked} onChange={e => onChange(e.target.checked)} />
        {' '}{label}
      </label>
      {help && <p className="muted help">{help}</p>}
    </div>
  )
}

function TextareaField({ id, label, value, onChange, help }: { id: string; label: string; value: string; onChange: (v: string) => void; help?: string }) {
  return (
    <div className="field">
      <FieldLabel id={id}>{label}</FieldLabel>
      <textarea id={id} value={value} onChange={e => onChange(e.target.value)} />
      {help && <p className="muted help">{help}</p>}
    </div>
  )
}

function AiForm({ onDone }: { onDone: () => void }) {
  const [form, setForm] = useState<AiForm | null>(null)
  const [loadError, setLoadError] = useState('')
  const [saving, setSaving] = useState(false)
  const [status, setStatus] = useState<{ ok: string; err: string }>({ ok: '', err: '' })
  const [confirmBypass, setConfirmBypass] = useState(false)
  const [clearKey, setClearKey] = useState(false)

  function load() {
    setLoadError('')
    api<AiSettingsResponse>('/api/settings/ai')
      .then(d => { setForm({ ...defaultAi, ...d.settings, api_key_secret: '', key_present: d.key_present }); setStatus({ ok: '', err: '' }) })
      .catch(err => setLoadError(err.message))
  }

  useEffect(() => { load() }, [])

  function validate(): string | null {
    if (!form) return null
    if (form.base_url && !/^https?:\/\//i.test(form.base_url)) return 'AI address must start with http:// or https://'
    if (form.max_steps < 1 || form.max_steps > 10) return 'Max steps must be between 1 and 10'
    return null
  }

  async function save() {
    if (!form) return
    setStatus({ ok: '', err: '' })
    const v = validate()
    if (v) { setStatus({ ok: '', err: v }); return }
    if (form.max_mode === 'bypass' && !confirmBypass) { setStatus({ ok: '', err: 'You must confirm that you understand the assistant can act without asking.' }); return }
    setSaving(true)
    try {
      const payload: Record<string, unknown> = { enabled: form.enabled, base_url: form.base_url, model: form.model, system_note: form.system_note, max_steps: form.max_steps, max_mode: form.max_mode, confirm_bypass: form.max_mode === 'bypass' ? confirmBypass : false }
      const typedKey = form.api_key_secret.trim()
      if (typedKey) payload.api_key_secret = typedKey
      else if (clearKey && form.key_present) payload.clear_api_key_secret = true
      const d = await api<AiSettingsResponse>('/api/settings/ai', { method: 'PUT', json: payload })
      setForm({ ...defaultAi, ...d.settings, api_key_secret: '', key_present: d.key_present })
      setClearKey(false)
      setStatus({ ok: 'Saved.', err: '' })
      onDone()
    } catch (err: any) {
      setStatus({ ok: '', err: err.message })
    } finally {
      setSaving(false)
    }
  }

  // A failed load must not leave defaults on screen: saving over the top of them would overwrite the saved configuration.
  if (!form) {
    if (loadError) return (
      <div className="card">
        <p className="error" role="alert">Could not load AI settings: {loadError}</p>
        <p className="muted">Saving stays disabled until they load so the saved configuration is not replaced with defaults.</p>
        <button type="button" onClick={load}>Try again</button>
      </div>
    )
    return <p role="status">Loading AI settings…</p>
  }

  return (
    <form className="card" onSubmit={e => { e.preventDefault(); save() }}>
      <fieldset>
        <legend>AI Assistant Settings</legend>
        <p className="muted">The AI assistant can only read results, never change anything. Questions and the AI's answers are sent to the address given above.</p>
        <CheckboxField id="ai.enabled" label="Enabled" checked={form.enabled} onChange={v => setForm(f => f && { ...f, enabled: v })} />
        <TextField id="ai.base_url" label="AI address" value={form.base_url} onChange={v => setForm(f => f && { ...f, base_url: v })} help="Any OpenAI-compatible endpoint, e.g. http://host:8080/v1" type="url" />
        <TextField id="ai.model" label="Model" value={form.model} onChange={v => setForm(f => f && { ...f, model: v })} help="The model name to use, e.g. gpt-4o" />
        <TextField id="ai.api_key_secret" label="API key secret name" value={form.api_key_secret}
          onChange={v => { setForm(f => f && { ...f, api_key_secret: v }); if (v) setClearKey(false) }}
          help={form.key_present
            ? 'The NAME of a server environment secret holding the key (never store the key itself here). Leave blank to keep the saved key, or type a new secret name to replace it.'
            : 'The NAME of a server environment secret holding the key (never store the key itself here). Leave empty for endpoints without a key.'} />
        <p className={form.key_present ? 'notice-box' : 'muted'} role="status">
          {form.key_present ? (clearKey ? 'The saved API key will be removed when you save.' : 'An API key reference is saved.') : 'No API key reference is saved.'}
        </p>
        {form.key_present && (
          <div className="field">
            <label htmlFor="ai.clear_api_key_secret">
              <input id="ai.clear_api_key_secret" type="checkbox" checked={clearKey}
                onChange={e => { setClearKey(e.target.checked); if (e.target.checked) setForm(f => f && { ...f, api_key_secret: '' }) }} />
              {' '}Stop using saved API key
            </label>
            {clearKey && <p className="muted help">Untick this to keep the saved key instead.</p>}
          </div>
        )}
        <TextareaField id="ai.system_note" label="System note" value={form.system_note} onChange={v => setForm(f => f && { ...f, system_note: v })} help="Optional extra instructions for the assistant." />
        <NumberField id="ai.max_steps" label="Max steps" value={form.max_steps} onChange={v => setForm(f => f && { ...f, max_steps: Math.max(1, Math.min(10, v)) })} min={1} help="Maximum reasoning steps (1-10)." />
        <div className="field">
          <FieldLabel id="ai.max_mode">Highest permission mode</FieldLabel>
          <select id="ai.max_mode" value={form.max_mode} onChange={e => setForm(f => f && { ...f, max_mode: e.target.value })}>
            {permissionModes.map(m => <option key={m.value} value={m.value}>{m.label}</option>)}
          </select>
          <p className="muted help">{permissionDescriptions[form.max_mode]}</p>
        </div>
        {form.max_mode === 'bypass' && (
          <div>
            <p className="error"><strong>Warning:</strong> Bypass mode lets the assistant act without asking. Use with great care.</p>
            <CheckboxField id="ai.confirm_bypass" label="I understand the assistant can act without asking" checked={confirmBypass} onChange={setConfirmBypass} />
          </div>
        )}
        <p className="muted">Deleting hosts or results, uninstalling agents, power cycling and account changes are never available to the assistant.</p>
      </fieldset>
      <div className="row">
        <button type="submit" disabled={saving}>Save</button>
        {status.ok && <p className="notice-box" role="status">{status.ok}</p>}
        {status.err && <p className="error" role="alert">{status.err}</p>}
      </div>
    </form>
  )
}

// What each tab is for, shown under the tabs. Plain words, because these settings change how the server treats your machines.
const BLURBS: Record<Tab, string> = {
  templates: 'Test templates are saved sets of tests that you can pick on the Run tests page. Save new ones there; remove them here. Removing a template does not remove any schedule.',
  cloud: 'Test cloud AI APIs on a dedicated agent, enter model prices and optional spend caps, and compare quality with cost. Provider keys are write-only. Cloud providers require multi-user or shared-password access because cloud calls spend money.',
  watchdog: 'What RigMetric does when a machine stops answering. The server counts a host as up while its agent is connected, and records an outage if the agent has been gone for 45 seconds. It can then switch the machine\'s smart plug off and on through Home Assistant to bring it back. These are the defaults for every machine; click a machine\'s name under Hardware to override them for that one. Power cycling is off until you turn it on, and the Home Assistant token is kept in a protected file on the server, never in the database.',
  ai: 'The Ask AI assistant answers questions about your results and hosts. Every question and answer is sent to the address you set here, which must be an OpenAI style chat API. The API key itself is not stored: you give the name of a secret on the server that holds it. Max mode limits what the assistant may do for you, and every change on this page is written to the audit log.',
  access: 'Tokens let scripts and AI command lines use the REST API and the MCP endpoint. Make one per tool, give it a name, and the audit log will show which token did what. A token is shown once and kept only as a hash, so if you lose it, reset it or remove it and make another.',
}

export default function Settings() {
  const [params, setParams] = useSearchParams()
  const [active, setActive] = useState<Tab>(() => {
    const t = params.get('tab')
    return t === 'watchdog' || t === 'ai' || t === 'access' || t === 'cloud' || t === 'templates' ? t : 'watchdog'
  })
  const admin = useCan('admin')
  const me = useMe()
  const tokenTab = me?.mode === 'open' || me?.mode === 'shared'   // the API token exists only in the single-user modes

  useEffect(() => {
    if (params.get('tab') !== active) {
      setParams({ tab: active })
    }
  }, [active, params, setParams])

  return (
    <section>
      <h1>Settings</h1>
      <div role="tablist" aria-label="Settings tabs">
        <button role="tab" aria-selected={active === 'watchdog'} tabIndex={active === 'watchdog' ? 0 : -1}
          onClick={() => setActive('watchdog')}
          onKeyDown={e => { if (e.key === 'ArrowRight') setActive(admin ? 'ai' : 'templates'); if (e.key === 'ArrowLeft') setActive('watchdog') }}>Watchdog and power</button>
        {admin && <button role="tab" aria-selected={active === 'ai'} tabIndex={active === 'ai' ? 0 : -1}
          onClick={() => setActive('ai')}
          onKeyDown={e => { if (e.key === 'ArrowRight') setActive(tokenTab ? 'access' : 'cloud'); if (e.key === 'ArrowLeft') setActive('watchdog') }}>AI assistant</button>}
        {admin && tokenTab && <button role="tab" aria-selected={active === 'access'} tabIndex={active === 'access' ? 0 : -1}
          onClick={() => setActive('access')}
          onKeyDown={e => { if (e.key === 'ArrowLeft') setActive('ai'); if (e.key === 'ArrowRight') setActive('cloud') }}>API access</button>}
        {admin && <button role="tab" aria-selected={active === 'cloud'} tabIndex={active === 'cloud' ? 0 : -1}
          onClick={() => setActive('cloud')}
          onKeyDown={e => { if (e.key === 'ArrowLeft') setActive(tokenTab ? 'access' : 'ai'); if (e.key === 'ArrowRight') setActive('templates') }}>Cloud providers</button>}
        <button role="tab" aria-selected={active === 'templates'} tabIndex={active === 'templates' ? 0 : -1}
          onClick={() => setActive('templates')}
          onKeyDown={e => { if (e.key === 'ArrowLeft') setActive(admin ? 'cloud' : 'watchdog') }}>Test templates</button>
      </div>
      <p className="lede">{BLURBS[active]}</p>
      <div role="tabpanel">
        {active === 'templates' ? (
          <TestTemplates />
        ) : active === 'cloud' && admin ? (
          <CloudProviders />
        ) : active === 'access' && tokenTab ? (
          <AccessSettings />
        ) : active === 'ai' ? (
          <AiForm onDone={() => {}} />
        ) : (
          <><GlobalRecovery />{admin && <GlobalDiscovery />}<Set_Discord /></>
        )}
      </div>
    </section>
  )
}
