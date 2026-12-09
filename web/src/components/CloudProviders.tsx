import { useEffect, useState } from 'react'
import { api } from '../api'
import { useLiveRefresh } from '../live'
import { useMe } from '../auth'

interface Model { id?: string; model: string; label: string; input_price: string | null; output_price: string | null; cached_input_price: string | null; price_date: string | null }
interface Provider { id?: string; name: string; kind: string; base_url: string; extra_headers: Record<string, string>; enabled: boolean; request_concurrency: number; budget_enabled: boolean; job_cap_usd: string | null; monthly_cap_usd: string | null; has_key?: boolean; monthly_spend_usd?: string; monthly_spend_unknown?: boolean; reserved_usd?: string; models: Model[] }
const Empty_Model = (): Model => ({ model: '', label: '', input_price: null, output_price: null, cached_input_price: null, price_date: null })
const Empty_Provider = (): Provider => ({ name: '', kind: 'openai', base_url: '', extra_headers: {}, enabled: true, request_concurrency: 1, budget_enabled: false, job_cap_usd: null, monthly_cap_usd: null, models: [Empty_Model()] })
const BASE = '/api/cloud-providers'

function ProviderForm({ provider, onSaved }: { provider: Provider; onSaved: (error?: string) => void }) {
  const [draft, setDraft] = useState(provider)
  const [headers, setHeaders] = useState(JSON.stringify(provider.extra_headers, null, 2))
  const [key, setKey] = useState('')
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [testJob, setTestJob] = useState('')
  const [testResult, setTestResult] = useState<any>(null)
  const change = (field: keyof Provider, value: any) => setDraft(d => ({ ...d, [field]: value }))
  useEffect(() => {
    if (!testJob || !provider.id) return
    let stopped = false
    const poll = async () => {
      try {
        const result = await api(`${BASE}/${provider.id}/test/${testJob}`)
        if (!stopped) { setTestResult(result); if (!['queued', 'running'].includes(result.status)) setTestJob('') }
      } catch (e: any) { if (!stopped) { setError(e.message); setTestJob('') } }
    }
    void poll()
    const timer = window.setInterval(() => void poll(), 1000)
    return () => { stopped = true; window.clearInterval(timer) }
  }, [testJob, provider.id])
  const save = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setError(''); setNote('')
    let providerSaved = false
    try {
      const body = { name: draft.name, kind: draft.kind, base_url: draft.base_url, extra_headers: JSON.parse(headers), enabled: draft.enabled,
        request_concurrency: draft.request_concurrency, budget_enabled: draft.budget_enabled, job_cap_usd: draft.job_cap_usd, monthly_cap_usd: draft.monthly_cap_usd,
        models: draft.models.map(m => ({ id: m.id, model: m.model, label: m.label, input_price: m.input_price, output_price: m.output_price, cached_input_price: m.cached_input_price, price_date: m.price_date })) }
      const saved = await api<{ id: string }>(provider.id ? `${BASE}/${provider.id}` : BASE, { method: provider.id ? 'PUT' : 'POST', json: body })
      providerSaved = true
      if (key.trim()) { await api(`${BASE}/${saved.id}/key`, { method: 'PUT', json: { key } }); setKey('') }
      setNote('Provider saved.'); onSaved()
    } catch (e: any) { if (providerSaved) onSaved(`Provider saved, but the key could not be saved: ${e.message}`); else setError(e.message) } finally { setBusy(false) }
  }
  const removeKey = async () => {
    if (!window.confirm(`Remove the key for ${draft.name}?`)) return
    setError('')
    try { await api(`${BASE}/${provider.id}/key`, { method: 'DELETE' }); setNote('Key removed.'); onSaved() } catch (e: any) { setError(e.message) }
  }
  const test = async () => {
    setError(''); setTestResult(null)
    try { const result = await api<{ job_id: string }>(`${BASE}/${provider.id}/test`, { method: 'POST' }); setTestJob(result.job_id) } catch (e: any) { setError(e.message) }
  }
  return <article className="panel" aria-label={provider.name || 'New provider'}>
    <h2>{provider.name || 'Add cloud provider'}</h2>
    {error && <p className="error" role="alert">{error}</p>}{note && <p className="ok" role="status">{note}</p>}
    <form onSubmit={e => void save(e)}>
      <div className="filters">
        <label>Name<input value={draft.name} onChange={e => change('name', e.target.value)} required maxLength={120} /></label>
        <label>Kind<select value={draft.kind} onChange={e => change('kind', e.target.value)}><option value="openai">OpenAI chat compatible</option><option value="openai-responses">OpenAI Responses</option><option value="anthropic">Anthropic Messages</option><option value="azure-openai">Azure OpenAI / Foundry</option></select></label>
        <label>Base URL<input type="url" value={draft.base_url} onChange={e => change('base_url', e.target.value)} placeholder="https://api.example.test/v1" required /></label>
        <label>Request concurrency<input type="number" min={1} max={32} value={draft.request_concurrency} onChange={e => change('request_concurrency', Number(e.target.value))} required /></label>
        <label className="check"><input type="checkbox" checked={draft.enabled} onChange={e => change('enabled', e.target.checked)} />Enabled</label>
      </div>
      <label>Extra headers (JSON, no secrets)<textarea rows={3} value={headers} onChange={e => setHeaders(e.target.value)} spellCheck={false} /></label>
      <p className="muted">Only HTTP-Referer, X-Title, OpenAI-Organization, OpenAI-Project, anthropic-version and anthropic-beta metadata are accepted. Azure needs a deployment URL with an api-version query.</p>
      <label>API key<input type="password" autoComplete="new-password" value={key} onChange={e => setKey(e.target.value)} placeholder={provider.has_key ? 'New key (replaces the saved one)' : 'API key'} /></label>
      <p className="muted">{provider.has_key ? 'key set' : 'no key'}. Write-only, held in a protected file and delivered to the cloud agent in memory.</p>
      <h3>Models and prices</h3>
      <p className="muted">Enter prices in US dollars per one million tokens and the date you checked them. Prices change, so none are supplied. Zero or empty means no price set.</p>
      {draft.models.map((m, i) => <fieldset key={m.id ?? i}><legend>Model {i + 1}</legend><div className="filters">
        {(['model', 'label', 'input_price', 'output_price', 'cached_input_price', 'price_date'] as const).map(field => <label key={field}>{({ model: 'Model id', label: 'Display label', input_price: 'Input price', output_price: 'Output price', cached_input_price: 'Cached input price (optional)', price_date: 'As of' })[field]}
          <input type={field === 'price_date' ? 'date' : field.includes('price') ? 'number' : 'text'} step={field.includes('price') ? 'any' : undefined} min={field.includes('price') ? 0 : undefined} value={m[field] ?? ''} required={field === 'model' || field === 'label'} readOnly={field === 'model' && !!m.id} onChange={e => change('models', draft.models.map((x, j) => j === i ? { ...x, [field]: e.target.value || null } : x))} /></label>)}
      </div></fieldset>)}
      <p><button type="button" onClick={() => change('models', [...draft.models, Empty_Model()])}>Add model</button></p>
      <h3>Budgets</h3>
      <label className="check"><input type="checkbox" checked={draft.budget_enabled} onChange={e => change('budget_enabled', e.target.checked)} />Enforce budgets</label>
      <p className="muted">{draft.budget_enabled ? 'Set at least one cap. Known prices are required for budgeted requests.' : 'Budgets are off. No job or monthly spend limit is enforced.'}</p>
      <div className="filters">{(['job_cap_usd', 'monthly_cap_usd'] as const).map(field => <label key={field}>{field === 'job_cap_usd' ? 'Per-job cap (US$)' : 'Monthly cap (US$)'}<input type="number" step="any" min="0.000000000001" value={draft[field] ?? ''} onChange={e => change(field, e.target.value || null)} /></label>)}</div>
      {provider.id && <p>This month: {provider.monthly_spend_unknown ? 'cost unknown for earlier requests without a price' : `US$${Number(provider.monthly_spend_usd ?? 0).toFixed(6)}`}{provider.monthly_cap_usd && provider.budget_enabled ? ` of US$${provider.monthly_cap_usd}` : ', no monthly cap enforced'}.{Number(provider.reserved_usd ?? 0) > 0 ? ` US$${provider.reserved_usd} reserved for requests awaiting usage.` : ''}</p>}
      <div className="row"><button type="submit" className="primary" disabled={busy}>{busy ? 'Saving…' : 'Save provider'}</button>
        {provider.id && <><button type="button" disabled={!provider.has_key || !provider.enabled || !!testJob} onClick={() => void test()}>Test connection</button>{provider.has_key && <button type="button" className="danger" onClick={() => void removeKey()}>Remove key</button>}</>}
      </div>
    </form>
    {testJob && <p role="status">Testing on the cloud agent…</p>}
    {testResult && !testJob && <p role="status">{testResult.success ? 'Connection succeeded' : 'Connection failed'}: HTTP {testResult.status_code ?? 'not reported'}, {testResult.latency_ms == null ? 'latency not reported' : `${Number(testResult.latency_ms).toFixed(1)} ms`}{testResult.reason ? `, ${testResult.reason}` : ''}.</p>}
  </article>
}

export default function CloudProviders() {
  const me = useMe()
  const [providers, setProviders] = useState<Provider[]>([])
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)
  const [revision, setRevision] = useState(0)
  const available = me?.mode === 'multi' || me?.mode === 'shared'
  const load = async (message = '') => {
    try { const data = await api<{ providers: Provider[] }>(BASE); setProviders(data.providers); setError(message); setAdding(false); setRevision(r => r + 1) } catch (e: any) { setError(e.message) }
  }
  useEffect(() => { if (available) void load() }, [available])
  useLiveRefresh(['cloud.usage', 'cloud.reserved'], () => {
    if (available) void api<{ providers: Provider[] }>(BASE).then(data => setProviders(rows => rows.map(p => {
      const current = data.providers.find(row => row.id === p.id)
      return current ? { ...p, monthly_spend_usd: current.monthly_spend_usd, monthly_spend_unknown: current.monthly_spend_unknown, reserved_usd: current.reserved_usd } : p
    }))).catch(e => setError(e.message))
  })
  if (!available) return <div className="notice-box" role="note"><strong>Cloud providers are unavailable.</strong> Anyone who can reach an open server could spend the owner's money. Set <code>RIGMETRIC_SHARED_SECRET=true</code> and <code>RIGMETRIC_ACCESS_PASSWORD</code> (at least 12 characters), or turn on <code>RIGMETRIC_MULTI_USER=true</code>. Development mode (<code>RIGMETRIC_AUTH=off</code>) also disables cloud providers.</div>
  return <div>{error && <p className="error" role="alert">{error}</p>}<p className="muted">Cloud requests run on a dedicated cloud agent. Speed measures the network and provider load. Test connection makes one tiny paid request using the first saved model. Save edits before testing.</p>
    {providers.map(p => <ProviderForm key={`${p.id}-${revision}`} provider={p} onSaved={message => void load(message)} />)}
    {adding ? <ProviderForm provider={Empty_Provider()} onSaved={message => void load(message)} /> : <button type="button" onClick={() => setAdding(true)}>Add provider</button>}
  </div>
}
