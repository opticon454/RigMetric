import { useState } from 'react'
import { api } from '../api'
import { useCan } from '../auth'
import { useFetch } from '../hooks'

export default function TestTemplates() {
  const plans = useFetch<{ id: string; name: string; is_template: boolean; steps: { test: string }[] }[]>('/api/plans')
  const canRemove = useCan('operator')
  const [error, setError] = useState('')
  const templates = (plans.data ?? []).filter(p => p.is_template)
  const remove = async (id: string, name: string) => {
    if (!window.confirm(`Remove the template "${name}"?`)) return
    setError('')
    try { await api(`/api/plans/${id}`, { method: 'DELETE' }); await plans.reload() } catch (e: any) { setError(e.message) }
  }
  return (
    <div className="panel">
      <h2>Test templates</h2>
      {(error || plans.error) && <p className="error" role="alert">{error || String(plans.error)}</p>}
      {plans.data && templates.length === 0 && <p className="muted">No templates saved yet.</p>}
      <ul className="plain catalogue">{templates.map(p => (
        <li key={p.id}><div><strong>{p.name}</strong><div className="muted">{p.steps.map(s => s.test).join(', ')}</div></div>
          {canRemove && <button type="button" onClick={() => void remove(p.id, p.name)} aria-label={`Remove template ${p.name}`}>Remove</button>}</li>))}</ul>
    </div>
  )
}
