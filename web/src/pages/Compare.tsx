import { Link, useSearchParams } from 'react-router-dom'
import { type Run, type RunComparison, type RunSettings, type Summary, type QualityScore } from '../api'
import { num, label, Format_Cost, Format_Interval, Format_QualityScore } from '../format'
import { useFetch } from '../hooks'
import { Get_TelemetryRows } from '../telemetry'

interface Item { run: Run & { settings?: RunSettings }; stats: Record<string, Summary | null>; quality: QualityScore[]; versus_first?: RunComparison }

interface ComparisonResponse {
  runs: Item[]
  hosts: { comparisons: (RunComparison & { against: string; run_id: string })[] }[]
}

const Get_RunLabel = (run: Run) => label(run.family || run.model || 'Unnamed model', run.quantisation)

function Format_Verdict(comparison: RunComparison, first: string) {
  switch (comparison.verdict) {
    case 'a better': return `${first} is better`
    case 'b better': return 'this run is better'
    case 'not comparable': return `not comparable: ${comparison.reason}`
    default: return comparison.verdict
  }
}

function ComparisonDetail({ comparison }: { comparison: RunComparison }) {
  if (comparison.kind === 'quality') return <>
    {'odds_ratio' in comparison && <div>Odds ratio (first over this run) {num(comparison.odds_ratio, 2)} ({Format_Interval(comparison.ci95)})</div>}
    <div>{num(comparison.questions, 0)} questions compared. Only the first got {num(comparison.only_a, 0)} right, and only this run got {num(comparison.only_b, 0)} right.</div>
  </>
  if (comparison.kind === 'speed') return <>
    {'ratio' in comparison && <div>Decode rate ratio (first over this run) {num(comparison.ratio, 2)} ({Format_Interval(comparison.ci95)})</div>}
    <div>Hardware {comparison.hardware}</div>
    {comparison.note && <div>{comparison.note}</div>}
  </>
  return comparison.note ?? null
}

export default function Compare() {
  const [sp] = useSearchParams()
  const ids = sp.get('ids') ?? ''
  const { data: response, error } = useFetch<ComparisonResponse>(ids ? `/api/compare?ids=${ids}` : null)
  if (!ids) return <p>Pick two or more runs on the <Link to="/runs">Runs</Link> page.</p>
  if (error) return <p className="error" role="alert">{error}</p>
  if (!response) return <p>Loading.</p>
  const data = response.runs
  const first = data[0]?.run
  const qualityVerdicts = new Map(response.hosts.flatMap(group => group.comparisons)
    .filter(c => c.against === first?.id).map(c => [c.run_id, c]))
  const verdicts = data.map(item => item.versus_first ?? qualityVerdicts.get(item.run.id))
  const qualityRuns = data.map(item => item.run).filter(run => run.kind === 'quality')
  const differentMachines = new Set(qualityRuns.map(run => run.host_id ?? run.host_name).filter(Boolean)).size > 1
  const unknownMachine = qualityRuns.length > 1 && qualityRuns.some(run => !run.host_id)
  const rows: [string, (i: Item) => string][] = [
    ['Host', i => i.run.host_name ?? 'n/a'], ['Engine', i => `${i.run.engine ?? ''} ${i.run.engine_version?.slice(0, 8) ?? ''}`], ['GPUs', i => i.run.gpu_mode ?? 'n/a'],
    ...(data.some(i => i.run.gpu_mode === 'cloud') ? [['Cost (US$)', (i: Item) => Format_Cost(i.run) || 'n/a']] as [string, (i: Item) => string][] : []),
    ...(data.some(i => i.run.settings?.set_title) ? [['Benchmark', (i: Item) => i.run.settings?.set_title ?? 'n/a']] as [string, (i: Item) => string][] : []),
    ['Prompt tokens', i => String(i.run.prompt_tokens ?? 'n/a')], ['Context reserved', i => String(i.run.context ?? 'n/a')],
    ['Decode tokens/s (p50)', i => num(i.stats.decode_tps?.p50 ?? i.run.summary?.medians?.decode_tokens_per_second, 1)],
    ['Prefill tokens/s (p50)', i => num(i.stats.prefill_tps?.p50 ?? i.run.summary?.medians?.prefill_tokens_per_second, 1)],
    ['Time to first token ms (p50)', i => num(i.stats.ttft_ms?.p50, 1)], ['Time to first token ms (p99)', i => num(i.stats.ttft_ms?.p99, 1)],
    ['Request latency ms (p50)', i => num(i.stats.latency_ms?.p50, 1)], ['Inter token latency ms (avg)', i => num(i.stats.itl_ms?.avg, 2)],
  ]
  const telemetry = data.map(i => Get_TelemetryRows(i.run))
  const telemetryLabels = [...new Set(telemetry.flatMap(rows => [...rows.keys()]))]
  const sets = [...new Set(data.flatMap(i => i.quality.map(q => q.set_name)))].sort()
  const firstLabel = data.length > 0 ? Get_RunLabel(data[0].run) : ''
  return (
    <section>
      <h1>Compare runs</h1>
      {differentMachines && <p className="notice-box">Quality runs from different machines have no verdict against each other.</p>}
      {unknownMachine && <p className="notice-box">A quality run with an unknown machine has no verdict.</p>}
      {data.some(i => i.run.gpu_mode === 'cloud') && <p className="notice-box">Cloud speed includes network latency and provider load. Local speed measures the configured hardware.</p>}
      <div className="scroll"><table>
        <thead><tr><th>Measure</th>{data.map(i => <th key={i.run.id} className="r"><Link to={`/runs/${i.run.id}`}>{Get_RunLabel(i.run)}</Link></th>)}</tr></thead>
        <tbody>
          {verdicts.some(Boolean) && <>
            <tr><th scope="row">Verdict against {firstLabel}</th>{data.map((i, index) => <td key={i.run.id} className="r">{verdicts[index] && Format_Verdict(verdicts[index], firstLabel)}</td>)}</tr>
            <tr><th scope="row">Comparison details</th>{data.map((i, index) => <td key={i.run.id} className="r muted">{verdicts[index] && <ComparisonDetail comparison={verdicts[index]} />}</td>)}</tr>
          </>}
          {rows.map(([t, f]) => <tr key={t}><td>{t}</td>{data.map(i => <td key={i.run.id} className="r">{f(i)}</td>)}</tr>)}
          {telemetryLabels.map(name => <tr key={name}><th scope="row">{name}</th>{data.map((i, index) =>
            <td key={i.run.id} className="r">{telemetry[index].get(name) ?? 'n/a'}</td>)}</tr>)}
          {sets.map(s => <tr key={s}><td>Quality: {s} (%)</td>{data.map(i => {
            const score = i.quality.find(q => q.set_name === s)
            return <td key={i.run.id} className="r">{Format_QualityScore(score?.percent, score?.extra)}</td>
          })}</tr>)}
        </tbody>
      </table></div>
    </section>
  )
}
