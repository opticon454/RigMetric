import { useEffect, useState } from 'react'
import { api } from '../api'
import { useMe } from '../auth'
import { when } from '../format'

interface Row { id: string; name: string; created_at: string; last_used: string | null }
interface Made { id: string; name: string; token: string }

// The API tokens of the single-user modes. Each has a name (the audit log says which token did what), is shown once, is kept only as a hash,
// and can be reset (a new secret under the same name) or removed. A lost token cannot be read back.
export default function AccessSettings() {
  const me = useMe()
  const [rows, setRows] = useState<Row[] | null>(null)
  const [name, setName] = useState('')
  const [made, setMade] = useState<Made | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState<'' | 'done' | 'failed'>('')
  const load = () => api<Row[]>('/api/access-tokens').then(setRows).catch(e => setError(e.message))
  useEffect(() => { void load() }, [])
  const show = (m: Made) => { setMade(m); setCopied('') }
  const make = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setError('')
    try { show(await api<Made>('/api/access-tokens', { method: 'POST', json: { name } })); setName(''); await load() } catch (err: any) { setError(err.message) } finally { setBusy(false) }
  }
  const reset = async (r: Row) => {
    if (!window.confirm(`Reset "${r.name}"? Its current token stops working at once and a new one is shown once.`)) return
    setError('')
    try { show(await api<Made>(`/api/access-tokens/${r.id}/reset`, { method: 'POST' })); await load() } catch (err: any) { setError(err.message) }
  }
  const rename = async (r: Row) => {
    const next = window.prompt('New name for this token', r.name)?.trim()
    if (!next || next === r.name) return
    setError('')
    try { await api(`/api/access-tokens/${r.id}`, { method: 'PATCH', json: { name: next } }); if (made?.id === r.id) setMade({ ...made, name: next }); await load() } catch (err: any) { setError(err.message) }
  }
  const remove = async (r: Row) => {
    if (!window.confirm(`Remove "${r.name}"? Anything using it stops working.`)) return
    setError('')
    try { await api(`/api/access-tokens/${r.id}`, { method: 'DELETE' }); if (made?.id === r.id) setMade(null); await load() } catch (err: any) { setError(err.message) }
  }
  // The clipboard API needs HTTPS (or localhost); over plain HTTP on a LAN address fall back to the old selection-and-copy command.
  const copy = async () => {
    if (!made) return
    try { await navigator.clipboard.writeText(made.token); setCopied('done'); return } catch { /* fall back below */ }
    const box = document.createElement('textarea')
    box.value = made.token; box.style.position = 'fixed'; box.style.opacity = '0'
    document.body.appendChild(box); box.select()
    try { setCopied(document.execCommand('copy') ? 'done' : 'failed') } catch { setCopied('failed') } finally { box.remove() }
  }
  return (
    <div className="panel">
      <h2>API access</h2>
      {me?.mode === 'open' && <div className="notice-box" role="note"><strong>Open access.</strong> The web interface asks for no password, so anyone who can reach this page can control the lab. Set <code>RIGMETRIC_SHARED_SECRET=true</code> (and an access password) to require one, or keep the server behind a proxy or VPN that does.</div>}
      {error && <p className="error" role="alert">{error}</p>}
      <form className="filters" onSubmit={make}>
        <label>Name<input value={name} onChange={e => setName(e.target.value)} placeholder="for example Claude Code" maxLength={60} required /></label>
        <button type="submit" className="primary" disabled={busy}>Make a token</button>
      </form>
      {made && <div className="notice-box" role="status"><p><strong>Copy "{made.name}" now.</strong> It is not stored in a form that can be shown again; if you lose it, reset it.</p><code className="token">{made.token}</code>
        <p className="row"><button type="button" onClick={() => void copy()}>Copy token</button>{copied === 'done' && <span className="ok" role="status">Copied</span>}{copied === 'failed' && <span className="error" role="alert">Could not copy: select the token above and copy it yourself.</span>}</p>
        <p className="muted">Use it as <code>Authorization: Bearer {'<token>'}</code>, for example <code>curl -H "Authorization: Bearer …" {window.location.origin}/api/runs</code>.</p></div>}
      <div className="scroll"><table className="stack"><thead><tr><th>Name</th><th>Created</th><th>Last used</th><th /></tr></thead>
        <tbody>{(rows ?? []).map(r => (
          <tr key={r.id}><td className="wide lead">{r.name}</td><td data-label="Created">{when(r.created_at)}</td><td data-label="Last used">{r.last_used ? when(r.last_used) : 'never'}</td>
            <td className="row wide"><button type="button" onClick={() => void rename(r)} aria-label={`Rename ${r.name}`}>Rename</button><button type="button" onClick={() => void reset(r)} aria-label={`Reset ${r.name}`}>Reset</button><button type="button" className="danger" onClick={() => void remove(r)} aria-label={`Remove ${r.name}`}>Remove</button></td></tr>))}
          {rows !== null && rows.length === 0 && <tr><td colSpan={4}>No tokens yet: the REST API and MCP refuse every request from scripts until you make one.</td></tr>}</tbody></table></div>
    </div>
  )
}
