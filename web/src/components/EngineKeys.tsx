import { useEffect, useState } from 'react'
import { api } from '../api'

interface Row { name: string; engine: string | null; base_url: string | null; has_key: boolean; detected?: boolean; key_conflict?: boolean }

// The API key of each engine on a machine. Write-only: it is kept on the server, never shown again, and sent to this machine's agent, which holds it in memory.
export default function EngineKeys({ hostId }: { hostId: string }) {
  const [rows, setRows] = useState<Row[] | null>(null)
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [error, setError] = useState('')
  const [saved, setSaved] = useState('')
  const base = `/api/hosts/${hostId}/engine-keys`
  const load = () => api<{ engines: Row[] }>(base).then(d => setRows(d.engines)).catch(e => setError(e.message))
  useEffect(() => { void load() }, [hostId])
  const save = async (e: React.FormEvent, name: string) => {
    e.preventDefault(); setError(''); setSaved('')
    try { await api(`${base}/${encodeURIComponent(name)}`, { method: 'PUT', json: { key: drafts[name] } }); setDrafts(d => ({ ...d, [name]: '' })); setSaved(`Key saved for ${name}.`); await load() } catch (err: any) { setError(err.message) }
  }
  const remove = async (name: string) => {
    if (!window.confirm(`Remove the key for ${name}?`)) return
    setError(''); setSaved('')
    try { await api(`${base}/${encodeURIComponent(name)}`, { method: 'DELETE' }); setSaved(`Key removed for ${name}.`); await load() } catch (err: any) { setError(err.message) }
  }
  return (
    <div className="engine-keys">
      <p className="muted">Some model servers want an API key. Set one per engine endpoint, shared by all its model profiles. It is kept on the server, never shown again, and sent to this machine's agent, which holds it in memory only. After you save, the agent looks at its engines again so ones that needed a key list their models. This needs an agent that has been updated to this version.</p>
      {error && <p className="error" role="alert">{error}</p>}
      {saved && <p className="ok" role="status">{saved}</p>}
      {rows !== null && rows.length === 0 && <p className="muted">This machine has not reported any engine yet.</p>}
      <ul className="plain">{(rows ?? []).map(r => (
        <li key={r.name}>
          <form className="row" onSubmit={e => void save(e, r.name)}>
            <strong>{r.name.split('--', 1)[0]}</strong>{r.base_url && <span className="muted">{r.base_url}</span>}
            <span className={`status ${r.has_key ? 'complete' : 'skipped'}`}>{r.has_key ? 'key set' : 'no key'}</span>
            {r.key_conflict && <span className="muted">Model profiles have different saved keys. Save a replacement to use one key for this endpoint.</span>}
            {r.detected === false && <span className="muted">(not reported by the agent now)</span>}
            <input type="password" autoComplete="new-password" value={drafts[r.name] ?? ''} onChange={e => setDrafts(d => ({ ...d, [r.name]: e.target.value }))} placeholder={r.has_key ? 'New key (replaces the saved one)' : 'API key'} aria-label={`API key for ${r.name}`} />
            <button type="submit" disabled={!(drafts[r.name] ?? '').trim()}>Save key</button>
            {r.has_key && <button type="button" className="danger" onClick={() => void remove(r.name)} aria-label={`Remove the key for ${r.name}`}>Remove key</button>}
          </form>
        </li>))}
      </ul>
    </div>
  )
}
