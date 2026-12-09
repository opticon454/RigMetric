import { useState } from 'react'
import { qs } from '../api'
import { useMe } from '../auth'
import { when } from '../format'
import { useFetch } from '../hooks'

interface Entry { id: number; ts: string; username: string; action: string; target: string | null; detail: Record<string, any>; ip: string | null; channel: string | null; token_name: string | null }

export default function Audit() {
  const multi = !!useMe()?.multi_user
  const [user, setUser] = useState('')
  const [action, setAction] = useState('')
  const { data, error } = useFetch<Entry[]>(`/api/audit${qs({ username: user, action, limit: 300 })}`)
  return (
    <section>
      <h1>Audit log</h1>
      <form className="filters" onSubmit={e => e.preventDefault()}>
        {multi && <label>Person<input value={user} onChange={e => setUser(e.target.value)} /></label>}
        <label>Action starts with<input value={action} onChange={e => setAction(e.target.value)} placeholder={multi ? 'login, job, host, user' : 'login, job, host'} /></label>
      </form>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="scroll"><table className="stack"><thead><tr><th>When</th>{multi && <th>Who</th>}<th>Via</th><th>Token</th><th>Action</th><th>On</th><th>Detail</th><th>From</th></tr></thead>
        <tbody>{(data ?? []).map(e => <tr key={e.id}><td data-label="When">{when(e.ts)}</td>{multi && <td data-label="Who">{e.username}</td>}<td data-label="Via">{e.channel ?? (multi ? '' : e.username)}</td><td data-label="Token">{e.token_name ?? ''}</td><td data-label="Action">{e.action}</td><td data-label="On">{e.target}</td><td className="muted wide">{Object.keys(e.detail).length ? JSON.stringify(e.detail) : ''}</td><td data-label="From">{e.ip}</td></tr>)}
          {(data ?? []).length === 0 && <tr><td colSpan={8}>Nothing recorded.</td></tr>}</tbody></table></div>
    </section>
  )
}
