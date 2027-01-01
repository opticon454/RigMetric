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
  if (point.quality !== undefined) {
    const notes = point.members.flatMap(member => {
      const note = Get_QualityEngineNote(member)
      return note ? [`${note} on ${member.gpus}`] : []
    })
    return [`Quality ${num(point.quality, 1)}`, ...notes].join(', ')
  }
  switch (related?.reason) {
    case 'other_gpu': {
      const engines = [...new Set(related.sources.map(source => source.engine || 'an unrecorded engine'))]
      return `Related quality ${num(related.score, 1)} from ${engines.join(', ')} on ${related.sources[0]?.gpu_mode || 'an unrecorded GPU setup'}`
    }
    case 'other_version': return 'Quality tested with a different test version'
    case 'other_thinking': return 'Quality tested in the other thinking mode'
    case 'other_quantisation': {
      const quants = new Map(related.sources.map(source => [source.quantisation?.toLowerCase(), source.quantisation]))
      return `Quality tested at a different quantisation (${[...quants.values()].map(quant => quant || 'unrecorded').join(', ')})`
    }
    case 'insufficient_sets': return 'Too few matching quality sets'
    case 'not_tested': return 'No eligible quality tests for this model on this machine'
    default: return 'No matching quality score'
  }
}

export function Show_QualityRun({ source }: { source: QualitySource }) {
  return <Link to={`/runs/${source.run_id}`}>{QUALITY_SETS[source.set_name] ?? source.set_name} ({source.run_id.slice(0, 8)})</Link>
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
