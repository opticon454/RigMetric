import { Set_Destination } from '../components/Set-Discord'
import { useState } from 'react'
import { api, type Me } from '../api'
import { when } from '../format'
import { useFetch } from '../hooks'

interface Token { id: string; name: string; scope: 'system' | 'user'; created_at: string; expires_at: string | null; last_used: string | null; revoked_at: string | null }

export default function Account({ me, onChanged }: { me: Me; onChanged: () => void }) {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [again, setAgain] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const tokens = useFetch<Token[]>('/api/auth/tokens')
  const [name, setName] = useState('')
  const [shown, setShown] = useState(me.display_name)
  const [scope, setScope] = useState('system')
  const [days, setDays] = useState('')
  const [made, setMade] = useState<string | null>(null)

  const change = async (e: React.FormEvent) => {
    e.preventDefault(); setMsg(null)
    if (next !== again) { setMsg({ ok: false, text: 'The new passwords do not match.' }); return }
    try { await api('/api/auth/password', { method: 'POST', json: { current_password: current, new_password: next } }); setMsg({ ok: true, text: 'Password changed. Other browsers have been signed out.' }); setCurrent(''); setNext(''); setAgain(''); onChanged() }
    catch (err: any) { setMsg({ ok: false, text: err.message }) }
  }
  const create = async (e: React.FormEvent) => {
    e.preventDefault(); setMade(null)
    try { const r = await api('/api/auth/tokens', { method: 'POST', json: { name, scope: me.role === 'admin' ? scope : 'user', expires_days: days ? Number(days) : null } }); setMade(r.token); setName(''); setDays(''); void tokens.reload() }
    catch (err: any) { setMsg({ ok: false, text: err.message }) }
  }
  return (
    <section>
      <h1>Account</h1>
      <p>Signed in as <strong>{me.display_name}</strong> ({me.username}), role <strong>{me.role}</strong>.</p>
      {me.must_change_password && <p className="notice-box" role="alert">Your password was set by an administrator. Choose your own before you continue.</p>}
      {!me.must_change_password && <form className="panel narrow" onSubmit={async e => { e.preventDefault(); try { await api('/api/auth/me', { method: 'PATCH', json: { display_name: shown } }); setMsg({ ok: true, text: 'Display name changed.' }); onChanged() } catch (err: any) { setMsg({ ok: false, text: err.message }) } }}>
        <h2>Display name</h2>
        <p className="muted">Shown wherever the interface says who started something. Everything you started follows the new name.</p>
        <label>Shown as<input value={shown} onChange={e => setShown(e.target.value)} maxLength={60} required /></label>
        <button type="submit">Save name</button>
      </form>}
      <form className="panel narrow" onSubmit={change}>
        <h2>Change password</h2>
        <label>Current password<input type="password" value={current} onChange={e => setCurrent(e.target.value)} autoComplete="current-password" required /></label>
        <label>New password (at least 12 characters)<input type="password" value={next} onChange={e => setNext(e.target.value)} autoComplete="new-password" minLength={12} required /></label>
        <label>New password again<input type="password" value={again} onChange={e => setAgain(e.target.value)} autoComplete="new-password" minLength={12} required /></label>
        <button type="submit" className="primary">Change password</button>
        {msg && <p className={msg.ok ? 'ok' : 'error'} role={msg.ok ? 'status' : 'alert'}>{msg.text}</p>}
      </form>
      {!me.must_change_password && (
        <div className="panel">
          <h2>Personal API tokens</h2>
          <p className="muted">For scripts and AI command lines (the MCP endpoint). A token acts with your role. It is shown once; keep it safe.</p>
          <form className="filters" onSubmit={create}>
            <label>Name<input value={name} onChange={e => setName(e.target.value)} placeholder="for example Claude Code" required /></label>
            {me.role === 'admin'
              ? <label>Controls<select value={scope} onChange={e => setScope(e.target.value)}><option value="system">The whole system (my role: {me.role})</option><option value="user">Only what I created</option></select></label>
              : <p className="muted">Your tokens can only change what you created.</p>}
            <label>Expires after (days, optional)<input type="number" min={1} value={days} onChange={e => setDays(e.target.value)} /></label>
            <button type="submit">Create token</button>
          </form>
          {made && <div className="notice-box" role="status"><strong>Copy this now, it will not be shown again:</strong><code className="token">{made}</code></div>}
          <div className="scroll"><table><thead><tr><th>Name</th><th>Controls</th><th>Created</th><th>Last used</th><th>Expires</th><th /></tr></thead>
            <tbody>{(tokens.data ?? []).map(t => (
              <tr key={t.id}><td>{t.name}</td><td>{t.scope === 'user' ? 'Only what I created' : 'The whole system'}</td><td>{when(t.created_at)}</td><td>{t.last_used ? when(t.last_used) : 'never'}</td><td>{t.expires_at ? when(t.expires_at) : 'never'}</td>
                <td>{t.revoked_at ? <span className="status failed">revoked</span> : <><button type="button" onClick={async () => { const next = window.prompt('New name for this token', t.name)?.trim(); if (!next || next === t.name) return; try { await api('/api/auth/tokens/' + t.id, { method: 'PATCH', json: { name: next } }); void tokens.reload() } catch (err: any) { setMsg({ ok: false, text: err.message }) } }} aria-label={`Rename ${t.name}`}>Rename</button> <button type="button" onClick={async () => { if (!window.confirm(`Reset "${t.name}"? Its current token stops working and a new one is shown once.`)) return; try { const r = await api('/api/auth/tokens/' + t.id + '/reset', { method: 'POST' }); setMade(r.token); void tokens.reload() } catch (err: any) { setMsg({ ok: false, text: err.message }) } }} aria-label={`Reset ${t.name}`}>Reset</button> <button type="button" className="danger" onClick={async () => { await api(`/api/auth/tokens/${t.id}`, { method: 'DELETE' }); void tokens.reload() }}>Revoke</button></>}</td></tr>))}
              {(tokens.data ?? []).length === 0 && <tr><td colSpan={6}>No tokens yet.</td></tr>}</tbody></table></div>
        </div>
      )}
      {!me.must_change_password && me.role !== 'viewer' && <Set_Destination />}
    </section>
  )
}
