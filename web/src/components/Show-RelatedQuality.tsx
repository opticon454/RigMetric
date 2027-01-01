import { Link } from 'react-router-dom'
import { QUALITY_SETS, type QualitySource, type TradeoffMember, type TradeoffPoint } from '../api'
import { num } from '../format'

export function Get_QualityEngineNote(member: TradeoffMember): string {
  const engines = member.quality_engines ?? []
  return engines.some(engine => member.speed_runs.some(run => run.engine !== engine))
    ? `quality from ${engines.map(engine => engine || 'an unrecorded engine').join(', ')}` : ''
}

export function Get_TradeQualityLabel(point: TradeoffPoint): string {
  const related = point.related_quality
  if (point.quality !== undefined) return `Quality ${num(point.quality, 1)}`
  const score = related?.score == null ? 'Quality tested' : `Related quality ${num(related.score, 1)}`
  switch (related?.reason) {
    case 'other_gpu':
    case 'other_setup': {
      const source = related.sources[0]
      return `${score} on ${source.gpu_mode}, ${source.engine ?? 'unrecorded engine'}${source.context ? `, context ${num(source.context, 0)}` : ''} (different ${related.differences?.join(', ')})`
    }
    case 'other_version': return `${score}, different test version`
    case 'other_thinking': return 'Quality tested in the other thinking mode'
    case 'other_quantisation': {
      const quants = new Map(related.sources.map(source => [source.quantisation?.toLowerCase(), source.quantisation]))
      return `Quality tested at a different quantisation (${[...quants.values()].map(quant => quant || 'unrecorded').join(', ')})`
    }
    case 'insufficient_sets': return `${score}, too few matching tests for a combined score`
    case 'excluded': return 'Quality tests were excluded from comparisons'
    case 'ineligible': return 'Quality tests fall outside the comparison rules'
    case 'invalid': return 'Quality tests did not produce a valid result'
    case 'other_test': return 'Quality measured on other tests'
    case 'not_tested': return 'No quality test recorded for this model on this machine'
    default: return 'No matching quality score'
  }
}

export function Show_QualityRun({ source }: { source: QualitySource }) {
  return <Link to={`/runs/${source.run_id}`}>{QUALITY_SETS[source.set_name] ?? source.set_name} ({source.question_count} questions, {source.run_id.slice(0, 8)})</Link>
}

export function Show_QualitySources({ sources }: { sources: QualitySource[] }) {
  const runs = [...new Map(sources.map(source => [source.run_id, source])).values()]
  if (!runs.length) return null
  const links = (items: QualitySource[]) => items.map(source => <div key={source.run_id}><Show_QualityRun source={source} /></div>)
  return <div className="quality-sources">
    {links(runs.slice(0, 3))}
    {runs.length > 3 && <details><summary>Show {runs.length - 3} more quality runs</summary>{links(runs.slice(3))}</details>}
  </div>
}
