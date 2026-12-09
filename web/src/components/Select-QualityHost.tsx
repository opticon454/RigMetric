import { type QualityHost } from '../api'
import { useFetch } from '../hooks'

export function useQualityHostOptions(selected = '') {
  const { data: hosts, error, reload } = useFetch<QualityHost[]>('/api/quality-hosts')
  const machine = hosts?.find(h => h.id === selected || h.name === selected) ?? hosts?.[0]
  return { hosts, machine, error, reload }
}

export function Select_QualityHost({ hosts, machine, onChange }: {
  hosts?: QualityHost[]; machine?: QualityHost; onChange: (id: string) => void
}) {
  if (!machine) return null
  return <label>Machine<select value={machine.id} onChange={e => onChange(e.target.value)}>
    {hosts?.map(h => <option key={h.id} value={h.id}>{h.name}</option>)}
  </select></label>
}
