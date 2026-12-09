import { useEffect, useState } from 'react'
import { api, type AuthStatus, type Me } from '../api'
import logo from '../assets/Show-RigMetricLogo.png'

export default function Login({ onDone }: { onDone: (me: Me) => void }) {
  const [status, setStatus] = useState<AuthStatus | null>(null)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [display, setDisplay] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => { api<AuthStatus>('/api/auth/status').then(setStatus).catch(e => setError(e.message)) }, [])

  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setError(''); setBusy(true)
    try {
      if (status?.setup_required) await api('/api/auth/setup', { method: 'POST', json: { username, password, display_name: display || username } })
      else await api('/api/auth/login', { method: 'POST', json: shared ? { password } : { username, password } })
      onDone(await api<Me>('/api/auth/me'))
    } catch (err: any) { setError(err.message) } finally { setBusy(false) }
  }
  if (!status) return <div className="auth-page"><p>{error || 'Loading.'}</p></div>
  const setup = status.setup_required
  const shared = status.mode === 'shared'   // one access password, no accounts
  return (
    <div className="auth-page">
      <form className="panel auth-card" onSubmit={submit}>
        <div className="auth-brand"><img src={logo} alt="RigMetric" /></div>
        <p className="muted">Measure every model, engine, and GPU rig.</p>
        <h1>{setup ? 'First-time setup' : 'Sign in'}</h1>
        {setup && <p className="muted">There are no accounts yet. Create the first administrator: this account can add everyone else.</p>}
        {!shared && <label>Username<input value={username} onChange={e => setUsername(e.target.value)} autoComplete="username" autoFocus required /></label>}
        {setup && <label>Display name<input value={display} onChange={e => setDisplay(e.target.value)} /></label>}
        <label>Password<input type="password" value={password} onChange={e => setPassword(e.target.value)} autoComplete={setup ? 'new-password' : 'current-password'} autoFocus={shared} required /></label>
        {setup && <p className="muted">At least 12 characters.</p>}
        {error && <p className="error" role="alert">{error}</p>}
        <button type="submit" className="primary wide" disabled={busy}>{setup ? 'Create administrator' : 'Sign in'}</button>
      </form>
    </div>
  )
}
