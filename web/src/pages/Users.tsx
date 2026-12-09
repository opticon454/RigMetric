import { useState } from 'react'
import { api, type Role, type UserRow } from '../api'
import { when } from '../format'
import { useFetch } from '../hooks'

const ROLES: Role[] = ['viewer', 'operator', 'admin']
const ROLE_HELP: Record<Role, string> = { viewer: 'can see everything', operator: 'can also build, queue and schedule runs', admin: 'can also manage hosts and people' }

export default function Users() {
  const { data, error, reload } = useFetch<UserRow[]>('/api/users')
  const [form, setForm] = useState({ username: '', display_name: '', role: 'viewer' as Role, password: '' })
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const act = async (fn: () => Promise<unknown>, ok: string) => { setMsg(null); try { await fn(); setMsg({ ok: true, text: ok }); void reload() } catch (e: any) { setMsg({ ok: false, text: e.message }) } }
  return (
    <section>
      <h1>People</h1>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="panel"><div className="scroll"><table className="stack">
        <thead><tr><th>Username</th><th>Name</th><th>Role</th><th>Last sign-in</th><th>Status</th><th /></tr></thead>
        <tbody>{(data ?? []).map(u => (
          <tr key={u.id}><td data-label="Username">{u.username}</td><td data-label="Name">{u.display_name}</td>
            <td data-label="Role"><select aria-label={`Role for ${u.username}`} value={u.role} onChange={e => act(() => api(`/api/users/${u.id}`, { method: 'PATCH', json: { role: e.target.value } }), `${u.username} is now ${e.target.value}.`)}>{ROLES.map(r => <option key={r} value={r}>{r}</option>)}</select></td>
            <td data-label="Last sign-in">{u.last_login ? when(u.last_login) : 'never'}</td>
            <td data-label="Status">{u.disabled ? <span className="status failed">disabled</span> : u.must_change_password ? <span className="status skipped">must change password</span> : <span className="status complete">active</span>}</td>
            <td className="row wide">
              <button type="button" onClick={() => act(() => api(`/api/users/${u.id}`, { method: 'PATCH', json: { disabled: !u.disabled } }), u.disabled ? `${u.username} can sign in again.` : `${u.username} is disabled and signed out.`)}>{u.disabled ? 'Enable' : 'Disable'}</button>
              <button type="button" onClick={() => { const n = prompt(`Display name for ${u.username}`, u.display_name)?.trim(); if (n) void act(() => api(`/api/users/${u.id}`, { method: 'PATCH', json: { display_name: n } }), `${u.username} is now shown as ${n}.`) }}>Rename</button>
              <button type="button" onClick={() => { const p = prompt(`New temporary password for ${u.username} (at least 12 characters). They must change it at their next sign-in.`); if (p) void act(() => api(`/api/users/${u.id}`, { method: 'PATCH', json: { password: p } }), `Password reset for ${u.username}.`) }}>Reset password</button>
              <button type="button" onClick={() => { if (confirm(`Delete ${u.username}? Their runs and history are kept.`)) void act(() => api(`/api/users/${u.id}`, { method: 'DELETE' }), `${u.username} deleted.`) }}>Delete</button></td></tr>))}</tbody></table></div></div>
      <form className="panel narrow" onSubmit={e => { e.preventDefault(); void act(async () => { await api('/api/users', { method: 'POST', json: form }); setForm({ username: '', display_name: '', role: 'viewer', password: '' }) }, `Created ${form.username}. They choose their own password at first sign-in.`) }}>
        <h2>Add a person</h2>
        <label>Username<input value={form.username} onChange={e => setForm({ ...form, username: e.target.value })} required /></label>
        <label>Display name<input value={form.display_name} onChange={e => setForm({ ...form, display_name: e.target.value })} /></label>
        <label>Role<select value={form.role} onChange={e => setForm({ ...form, role: e.target.value as Role })}>{ROLES.map(r => <option key={r} value={r}>{r}: {ROLE_HELP[r]}</option>)}</select></label>
        <label>Temporary password (at least 12 characters)<input type="password" value={form.password} onChange={e => setForm({ ...form, password: e.target.value })} autoComplete="new-password" minLength={12} required /></label>
        <button type="submit" className="primary">Create</button>
        {msg && <p className={msg.ok ? 'ok' : 'error'} role={msg.ok ? 'status' : 'alert'}>{msg.text}</p>}
      </form>
    </section>
  )
}
