import { useQualityHostOptions } from '../components/Select-QualityHost'
import MultiSelect from '../components/MultiSelect'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { QUALITY_SETS, qs, type Standings as StandingsData, type Thinking, type TestDef } from '../api'
import { Format_Interval, Format_QualityScore, label, num } from '../format'
import { useFetch } from '../hooks'

const VERDICTS = {
  best: 'best',
  'a better': 'worse than the best',
  'b better': 'better than the best',
  equivalent: 'equivalent to the best',
  'too close to call': 'too close to call',
}
const COLUMNS = ['Rank', 'Model', 'Engine', 'Host', 'GPUs', 'Score (%)', 'Correct', 'Against the best']

function SetStandings({ set, title, thinking, hosts }: { set: string; title: string; thinking: Thinking; hosts: string }) {
  const { data, error, loading } = useFetch<StandingsData>(`/api/standings${qs({ set, thinking, hosts })}`)
  const wanted = hosts.split(',')
  const standings = data?.set === set && data.thinking === thinking && (hosts === 'all' || (data.machines.length === wanted.length && data.machines.every(m => wanted.includes(m.name)))) ? data : undefined
  const heading = standings?.set_title ?? title
  return (
    <section aria-label={heading}>
      <h2>{heading}</h2>
      {error && !loading ? <p className="error" role="alert">{error}</p> : standings ? <>
        {standings.method_id && <p className="muted">Test version <code title={standings.method_id}>{standings.method_id.slice(0, 8)}</code></p>}
        {standings.other_versions > 0 && <p className="muted">{num(standings.other_versions, 0)} results from other test versions are not shown.</p>}
        {standings.public_set_label && <p className="muted">{standings.public_set_label}</p>}
        {standings.note && <p className="muted">{standings.note}</p>}
        {standings.rows.length > 0 ? <div className="scroll"><table className="stack">
          <thead><tr>{COLUMNS.map(column => <th key={column} scope="col">{column}</th>)}</tr></thead>
          <tbody>{standings.rows.map(row => {
            const comparison = row.versus_best
            return <tr key={row.id}>
              <td data-label="Rank">{row.rank}</td>
              <td data-label="Model"><Link to={`/runs/${row.id}`}>{label(row.family || 'Unnamed model', row.quantisation)}</Link></td>
              <td data-label="Engine">{row.engine || 'n/a'}{row.engine_version && <div className="muted">{row.engine_version}</div>}{row.context != null && <div className="muted">Context {num(row.context, 0)}</div>}</td>
              <td data-label="Host">{row.host_name || 'n/a'}</td>
              <td data-label="GPUs">{row.gpu_mode || 'n/a'}</td>
              <td data-label="Score (%)">{Format_QualityScore(row.percent, row)}
                {row.ci95 && <div className="muted">{Format_Interval(row.ci95, 1, '%')}</div>}
              </td>
              <td data-label="Correct">{num(row.correct, 0)} of {num(row.total, 0)}</td>
              <td data-label="Against the best">
                {comparison.verdict === 'not comparable' ? `not comparable: ${comparison.reason}` : VERDICTS[comparison.verdict]}
                {'odds_ratio' in comparison && <div className="muted">Odds ratio (best over this run) {num(comparison.odds_ratio, 2)} ({Format_Interval(comparison.ci95)})</div>}
              </td>
            </tr>
          })}</tbody>
        </table></div> : <p>No results for this set with thinking {thinking}.</p>}
      </> : <p>Loading.</p>}
    </section>
  )
}

export default function Standings() {
  const [sets, setSets] = useState<string[]>([])   // none ticked is every set
  const [thinking, setThinking] = useState<Thinking>('off')
  const [picked, setPicked] = useState<string[]>([])   // none ticked is all machines
  const { hosts, error: hostError } = useQualityHostOptions()
  const { data: tests } = useFetch<TestDef[]>('/api/tests')
  const titles: Record<string, string> = { ...QUALITY_SETS }
  for (const test of tests?.filter(t => t.group === 'Public benchmarks') ?? []) titles[test.id.slice('quality.'.length)] = test.title
  const shown = sets.length ? Object.keys(titles).filter(id => sets.includes(id)) : Object.keys(titles)

  return (
    <section>
      <h1>Standings</h1>
      <div className="filters">
        <MultiSelect label="Machine" all="All Machines" options={(hosts ?? []).map(h => h.name)} value={picked} onChange={setPicked} />
        <MultiSelect label="Quality set" options={Object.keys(titles)} show={id => titles[id] ?? id} value={sets} onChange={setSets} />
        <label>Thinking<select value={thinking} onChange={e => setThinking(e.target.value === 'on' ? 'on' : 'off')}>
          <option value="off">Off</option><option value="on">On</option>
        </select></label>
      </div>
      {hostError ? <p className="error" role="alert">{hostError}</p> : !hosts ? <p>Loading.</p> : hosts.length === 0 ? <p>No machines have been registered.</p>
        : shown.map(id => <SetStandings key={id} set={id} title={titles[id]} thinking={thinking} hosts={picked.join(',') || 'all'} />)}
    </section>
  )
}
