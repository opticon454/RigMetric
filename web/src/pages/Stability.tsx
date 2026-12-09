import { Link } from 'react-router-dom'
import { duration, when } from '../format'
import { useFetch } from '../hooks'
import { useLiveRefresh } from '../live'

interface Data { outages: { id: number; host: string; started_at: string; ended_at: string | null; cycles: number; run_id: string | null; seconds: number }[]; jobs: { id: string; host: string; status: string; reason: string | null; finished_at: string | null }[] }

export default function Stability() {
  const { data, error, reload } = useFetch<Data>('/api/dashboards/stability?days=90')
  useLiveRefresh(['host.outage', 'host.online', 'host.power_cycle', 'job.interrupted', 'job.missed'], () => { void reload() })
  if (error) return <p className="error" role="alert">{error}</p>
  if (!data) return <p>Loading.</p>
  return (
    <section>
      <h1>Stability and outages</h1>
      <p>Use this page to check whether a missing or failed result was caused by the machine rather than the model, and to spot a machine that keeps dropping out.</p>
      <ul className="muted">
        <li>An <strong>outage</strong> means a machine's agent was not connected for 45 seconds or more. The cause can be a crash, freeze, reboot, shutdown, network fault or stopped agent; the page does not say which. Machines in maintenance are not recorded.</li>
        <li><strong>Power cycles</strong> counts how often the server switched the machine off and on to recover it. This only happens where power control has been turned on.</li>
        <li><strong>Jobs</strong> that were interrupted, failed, missed or skipped are listed with the reason. Fix the cause before trusting that the rest of the machine's testing will finish.</li>
      </ul>
      <p><Link to="/docs/watchdog-power">More about outages and power cycling</Link></p>
      <div className="panel"><h2>Outages, last 90 days</h2>
        <div className="scroll"><table className="stack"><thead><tr><th>Host</th><th>Down since</th><th>Recovered</th><th className="r">Duration</th><th className="r">Power cycles</th><th>During run</th></tr></thead>
          <tbody>{data.outages.map(o => <tr key={o.id}><td data-label="Host">{o.host}</td><td data-label="Down since">{when(o.started_at)}</td><td data-label="Recovered">{o.ended_at ? when(o.ended_at) : <span className="status failed">still down</span>}</td><td className="r" data-label="Duration">{duration(o.seconds)}</td><td className="r" data-label="Power cycles">{o.cycles}</td><td>{o.run_id ? <Link to={`/runs/${o.run_id}`}>view run</Link> : ''}</td></tr>)}
            {data.outages.length === 0 && <tr><td colSpan={6}>No outages recorded.</td></tr>}</tbody></table></div></div>
      <div className="panel"><h2>Interrupted, failed, missed and skipped jobs</h2>
        <div className="scroll"><table className="stack"><thead><tr><th>Host</th><th>Status</th><th>Reason</th><th>Finished</th></tr></thead>
          <tbody>{data.jobs.map(j => <tr key={j.id}><td data-label="Host">{j.host}</td><td data-label="Status"><span className={`status ${j.status}`}>{j.status}</span></td><td className="wide">{j.reason}</td><td data-label="Finished">{when(j.finished_at)}</td></tr>)}
            {data.jobs.length === 0 && <tr><td colSpan={4}>None.</td></tr>}</tbody></table></div></div>
    </section>
  )
}
