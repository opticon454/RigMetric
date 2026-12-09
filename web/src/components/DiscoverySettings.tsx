import { useEffect, useState } from 'react'
import { api } from '../api'

const help = 'Local engines are found by trying an HTTP request on every port the machine is listening on. Turn this off to stop that (engines you configured and containers are still checked). Ports such as SMB (445) and SSH (22) are never tried.'

// App-wide default.
export function GlobalDiscovery() {
  const [on, setOn] = useState<boolean | null>(null)
  const [error, setError] = useState('')
  useEffect(() => { api<{ probe_listeners: boolean }>('/api/settings/discovery').then(d => setOn(d.probe_listeners)).catch(e => setError(e.message)) }, [])
  const save = async (value: boolean) => {
    setError('')
    try { await api('/api/settings/discovery', { method: 'PUT', json: { probe_listeners: value } }); setOn(value) } catch (e: any) { setError(e.message) }
  }
  return <fieldset><legend>Engine discovery</legend>
    {error && <p className="error" role="alert">{error}</p>}
    <label><input type="checkbox" disabled={on === null} checked={on ?? true} onChange={e => save(e.target.checked)} /> Probe listening ports for engines</label>
    <p className="muted help">{help} Applies to every machine that has no setting of its own.</p>
  </fieldset>
}

// One machine: inherit the app-wide default, or force on or off.
export function HostDiscovery({ hostId, value, onChange }: { hostId: string; value: boolean | null | undefined; onChange: () => void }) {
  const [error, setError] = useState('')
  const current = typeof value === 'boolean' ? String(value) : 'inherit'
  const save = async (v: string) => {
    setError('')
    try { await api(`/api/hosts/${hostId}/profile`, { method: 'PATCH', json: { probe_listeners: v === 'inherit' ? null : v === 'true' } }); onChange() } catch (e: any) { setError(e.message) }
  }
  return <p><label htmlFor={`probe-${hostId}`}><strong>Probe listening ports</strong></label>{' '}
    <select id={`probe-${hostId}`} value={current} onChange={e => save(e.target.value)}>
      <option value="inherit">Use app-wide setting</option><option value="true">On</option><option value="false">Off</option>
    </select>
    {error && <span className="error" role="alert"> {error}</span>}
    <span className="muted help"> {help}</span></p>
}
