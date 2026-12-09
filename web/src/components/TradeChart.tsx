import { useEffect, useId, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { Scatter, pointKey } from '../charts'
import TagChips from '../components/TagChips'
import { num, when } from '../format'
import type { Tradeoff, TradeoffPoint } from '../api'

function TradeTable({ data, onPick }: { data: Tradeoff; onPick: (p: TradeoffPoint) => void }) {
  const points = [...data.points, ...data.unscored]
  const pooled = points.some(p => p.host)
  return (
    <div className="scroll">
      <table><caption className="sr">Models by speed and quality</caption>
        <thead><tr><th>Rank</th><th>Model</th><th>Quantisation</th>{pooled && <th>Machine</th>}<th>GPU setup</th><th className="r">Tokens/s</th><th className="r">Quality</th><th className="r">Runs</th><th>Memory</th></tr></thead>
        <tbody>{points.map(p => <tr key={pointKey(p)}>
          <td>{p.frontier_rank ?? ''}</td><td>{p.family}<TagChips tags={p.tags} /></td><td>{p.quantisation}</td>{pooled && <td>{p.host}</td>}
          <td>{p.members.map(m => <div key={m.gpus}>{m.gpus}</div>)}</td><td className="r">{num(p.tps, 1)}</td>
          <td className="r">{p.quality === undefined ? 'not tested' : num(p.quality, 1)}</td>
          <td className="r">{p.runs > 1
            ? <button type="button" className="link" aria-haspopup="dialog" onClick={e => { e.currentTarget.focus(); onPick(p) }}>View {p.runs} runs</button>
            : <Link to={`/runs/${p.run_id}`}>View run</Link>}</td>
          <td>{p.bucket}</td>
        </tr>)}</tbody>
      </table>
    </div>
  )
}

function TradeRunsDialog({ point, onClose }: { point: TradeoffPoint; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const title = useId()
  const close = () => { dialog.current?.close(); onClose() }
  useEffect(() => {
    const modal = dialog.current!
    modal.showModal()
    return () => modal.close()
  }, [])
  return (
    <dialog ref={dialog} className="host-dialog" aria-labelledby={title} onCancel={e => { e.preventDefault(); close() }}>
      <div className="host-dialog-header">
        <h2 id={title}>Speed runs for {point.family} {point.quantisation}</h2>
        <button type="button" onClick={close}>Close</button>
      </div>
      <div className="host-dialog-content scroll">
        <table>
          <thead><tr><th>GPU setup</th><th>Run</th><th className="r">Tokens/s</th><th className="r">Setup quality</th></tr></thead>
          <tbody>{point.members.flatMap(member => member.speed_runs.map(run => (
            <tr key={run.id}>
              <td>{member.gpus}</td>
              <td><Link to={`/runs/${run.id}`}>
                {run.engine ? `${run.engine} · ` : ''}{when(run.finished_at)} · {run.id.slice(0, 8)}
              </Link></td>
              <td className="r">{num(run.tps, 1)}</td><td className="r">{member.quality === undefined ? 'not tested' : num(member.quality, 1)}</td>
            </tr>
          )))}</tbody>
        </table>
      </div>
    </dialog>
  )
}

export function TradeChart({ data, newKeys, loading }: { data: Tradeoff | null; newKeys?: Set<string>; loading?: boolean }) {
  const navigate = useNavigate()
  const [table, setTable] = useState(false)
  const [selected, setSelected] = useState<TradeoffPoint | null>(null)
  const pick = (p: TradeoffPoint) => {
    if (p.runs === 1) navigate(`/runs/${p.run_id}`)
    else setSelected(p)
  }
  if (loading && !data) return <p>Loading.</p>
  if (!data) return null
  return (
    <div>
      <div className="panel">
        {[...data.points, ...data.unscored].some(p => p.cloud) && <p className="notice-box">Cloud speed includes network latency and provider load. Cloud results measure endpoint service, rather than host hardware.</p>}
        <div className="legend-row">
          <span><i className="swatch frontier-sw" /> Best trade-off: nothing else shown is both faster and better</span>
          <span><i className="swatch other-sw" /> Other results, dot size is the number of runs</span>
          <button type="button" className="link" onClick={() => setTable(t => !t)} aria-pressed={table}>{table ? 'Show as chart' : 'Show as table'}</button>
        </div>
        {table ? <TradeTable data={data} onPick={pick} /> : data.points.length + data.unscored.length ? <Scatter points={data.points} unscored={data.unscored} frontier={data.frontier} newKeys={newKeys} onPick={pick} /> : <p>No model has a speed result for this filter.</p>}
      </div>
      {selected && <TradeRunsDialog point={selected} onClose={() => setSelected(null)} />}
      <p className="muted">{data.footnote} Setup quality is the mean percent over {data.sets.join(', ')} (at least {data.min_sets ?? 2} sets). Hollow dots below the chart show speed results without a matching quality score.</p>
      {data.unscored.length > 0 && (
        <details><summary>Unscored results ({data.unscored.length})</summary>
          <div className="scroll"><table><thead><tr><th>Model</th><th>Quantisation</th>{data.unscored.some(p => p.host) && <th>Machine</th>}<th>GPU setup</th><th className="r">Tokens/s</th><th className="r">Runs</th><th>Memory</th></tr></thead>
            <tbody>{data.unscored.map(p => <tr key={pointKey(p)}><td>{p.family}<TagChips tags={p.tags} /></td><td>{p.quantisation}</td>{p.host && <td>{p.host}</td>}<td>{p.members.map(m => m.gpus).join(', ')}</td><td className="r">{num(p.tps, 1)}</td><td className="r">{p.runs}</td><td>{p.bucket}</td></tr>)}</tbody></table></div>
        </details>
      )}
    </div>
  )
}
