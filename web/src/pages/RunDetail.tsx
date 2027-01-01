import { Fragment, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api, type Run, type RunSettings, type Summary, type CloudEstimate, type QualityScore, type QualitySource } from '../api'
import { Histogram, LineChart } from '../charts'
import { duration, num, when, Format_OSRelease, Format_Cost, Format_Estimate, Format_QualityScore } from '../format'
import { useFetch } from '../hooks'
import TagChips from '../components/TagChips'
import { Show_QualityRun } from '../components/Show-RelatedQuality'
import { useLiveRefresh, type LiveEvent } from '../live'
import { useCan } from '../auth'
import { Get_TelemetryRows } from '../telemetry'

interface Detail {
  run: Run & { settings: RunSettings; hardware: Record<string, any>; job_status: string | null }
  stats: Record<string, Summary | null>
  samples: Record<string, any>[]
  quality: QualityScore[]
  related_quality_reason?: string
  related_quality?: (QualitySource & { differences: string[] })[]
  host: { name: string; os: string; arch: string; hardware: Record<string, any> } | null
  outages: { id: number; started_at: string; ended_at: string | null; cycles: number }[]
}

const ROWS: [string, string, number][] = [
  ['ttft_ms', 'Time to first token (ms)', 2], ['ttst_ms', 'Time to second token (ms)', 2], ['itl_ms', 'Inter token latency (ms)', 2], ['latency_ms', 'Request latency (ms)', 2],
  ['decode_tps', 'Output token throughput per user (tokens/s)', 2], ['prefill_tps', 'Prompt processing (tokens/s)', 2], ['output_tokens', 'Output sequence length (tokens)', 2], ['prompt_tokens', 'Input sequence length (tokens)', 2]]
const COLS = ['avg', 'min', 'max', 'p99', 'p90', 'p50', 'std'] as const

export default function RunDetail() {
  const { id } = useParams()
  const { data, error, reload } = useFetch<Detail>(`/api/runs/${id}`)
  const tel = useFetch<{ points: { ts: string; device: string; metric: string; value: number }[]; total: number }>(`/api/runs/${id}/telemetry`)
  const [showSamples, setShowSamples] = useState(false)
  const [rerunBusy, setRerunBusy] = useState(false)
  const [rerunMessage, setRerunMessage] = useState('')
  const canRun = useCan('operator')
  const canAnnotate = useCan('admin')
  const [annotationError, setAnnotationError] = useState('')
  const same = useMemo(() => (e: { run_id: string | null }) => e.run_id === id, [id])
  useLiveRefresh(['run.progress', 'run.finished', 'cloud.usage'], () => { void reload(); void tel.reload() }, same)
  useLiveRefresh(['job.started', 'job.finished'], () => { void reload() })
  useLiveRefresh(['telemetry'], () => { void tel.reload() }, same)
  // Reload the summary once when the running job first reports GPU throttling, so the reasons show while it runs.
  const newlyThrottled = useMemo(() => (e: LiveEvent) => e.run_id === id && e.payload.throttled && !data?.run.telemetry_summary?.throttled, [id, data])
  useLiveRefresh(['telemetry'], () => { void reload() }, newlyThrottled)

  if (error) return <p className="error" role="alert">{error}</p>
  if (!data) return <p>Loading.</p>
  const { run, stats, samples, quality: qualityRows, host, outages, related_quality: relatedQuality = [] } = data
  const quality = qualityRows.filter(q => q.percent != null)
  const hasResult = run.status === 'complete' && (run.summary?.validity?.status ?? 'complete') === 'complete'
  const qualityMessage = ({
    not_tested: 'No quality test recorded for this model on this machine.',
    other_quantisation: 'Quality tests used a different quantisation.',
    invalid: 'The quality tests did not produce a valid score.',
    unidentified_setup: 'The model or machine was not recorded.',
  } as Record<string, string>)[data.related_quality_reason ?? '']
  const telemetryRows = Get_TelemetryRows(run)
  const validity = run.summary?.validity
  const templateCheck = run.settings?.template_check
  const showNeedleDepth = run.settings?.set === 'needle'
  const rerun = async () => {
    setRerunBusy(true)
    setRerunMessage('')
    try {
      let confirmed = false
      if (run.gpu_mode === 'cloud') {
        const estimate = await api<CloudEstimate>(`/api/jobs/${run.job_id}/estimate`)
        if (!window.confirm(`Estimated cloud cost: ${Format_Estimate(estimate)}. Queue this paid run? Estimates are not spend limits.`)) return
        confirmed = true
      }
      await api(`/api/runs/${run.id}/rerun`, { method: 'POST', json: { cloud_confirmed: confirmed } })
      setRerunMessage(`Queued again on ${run.host_name ?? 'the original host'} with the saved test plan.`)
    } catch (e: any) { setRerunMessage(e.message) }
    finally { setRerunBusy(false) }
  }
  const inProgress = run.job_status === 'queued' || run.job_status === 'running'
  const stop = async () => {
    setRerunBusy(true)
    try {
      await api(`/api/jobs/${run.job_id}/cancel`, { method: 'POST' })
      setRerunMessage('Stop requested.')
      void reload()
    } catch (e: any) { setRerunMessage(e.message) }
    finally { setRerunBusy(false) }
  }
  const hw = { ...(host?.hardware ?? {}), ...(run.hardware ?? {}) }
  const osRelease = Format_OSRelease(hw.os_release) || host?.os
  const measured = samples.filter(s => s.phase === 'measured' && s.ok)
  const failed = samples.filter(s => s.phase === 'measured' && !s.ok)
  const interruptedQuality = run.kind === 'quality' && run.source === 'live' && ['interrupted', 'cancelled'].includes(run.status)
  const group = (m: string, dev: (d: string) => boolean) => (tel.data?.points ?? []).filter(p => p.metric === m && dev(p.device))
  const toSeries = (name: string, pts: { ts: string; value: number }[]) => ({ name, points: pts.map(p => ({ x: new Date(p.ts).getTime() / 1000, y: p.value })) })
  const devices = [...new Set((tel.data?.points ?? []).filter(p => p.device.startsWith('gpu')).map(p => p.device))].sort()
  const cpuTemperature = group('package_temp_c', d => d === 'cpu')
  return (
    <section>
      <p><Link to="/runs">Runs</Link> / {run.id.slice(0, 8)}</p>
      <h1>{run.family || run.model || 'Unnamed model'} {run.quantisation} <span className={`status ${run.status}`}>{run.status}</span>{run.telemetry_summary?.throttled && <> <span className="status throttled">throttled</span></>}</h1>
      {run.exclusion_reason && <p><strong>Excluded from comparisons.</strong> {run.exclusion_reason}</p>}
      {run.note && <p><strong>Note.</strong> {run.note}</p>}
      {canAnnotate && <details>
        <summary>Edit exclusion and note</summary>
        <form className="filters" key={run.id + (run.exclusion_reason ?? '') + (run.note ?? '')} onSubmit={async e => {
          e.preventDefault()
          const fields = new FormData(e.currentTarget)
          setAnnotationError('')
          try {
            await api('/api/runs/annotations', { method: 'PATCH', json: [{
              id: run.id, exclusion_reason: fields.get('exclusion_reason') || null, note: fields.get('note') || null,
            }] })
            await reload()
          } catch (error) { setAnnotationError(String(error)) }
        }}>
          <label>Exclusion reason<input name="exclusion_reason" defaultValue={run.exclusion_reason ?? ''} maxLength={2000} /></label>
          <label>Note<input name="note" defaultValue={run.note ?? ''} maxLength={2000} /></label>
          <button type="submit">Save</button>
        </form>
        {annotationError && <p className="error" role="alert">{annotationError}</p>}
      </details>}
      {run.status !== 'complete' && validity && <div className="notice-box" role="status">
        <strong>Validity: {validity.status}</strong>
        {!!validity.reasons?.length && <ul>{validity.reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul>}
      </div>}
      {run.legacy && <p className="notice-box" role="note">Legacy result: kept for reference, never ranked or compared.</p>}
      {run.gpu_mode === 'cloud' && <div className="notice-box" role="note"><strong>Cloud run.</strong> These speed measurements include network latency and provider load. They do not measure this host's hardware. Costs use provider-reported usage and the prices saved when this job started.</div>}
      {canRun && inProgress && <p><button type="button" onClick={() => void stop()} disabled={rerunBusy}>{run.job_status === 'running' ? 'Stop' : 'Cancel'}</button></p>}
      {canRun && !inProgress && <p><button type="button" onClick={() => void rerun()} disabled={rerunBusy || !run.job_id}>{rerunBusy ? 'Queuing…' : 'Run again'}</button>{!run.job_id && <span className="muted"> This run has no saved test plan.</span>}</p>}
      {rerunMessage && <p role="status">{rerunMessage}</p>}
      {(run.summary?.medians || quality.length > 0 || run.gpu_mode === 'cloud') && <div className="tiles">
        {([['decode_tokens_per_second', 'Decode tokens/s', 1], ['prefill_tokens_per_second', 'Prefill tokens/s', 1], ['request_seconds', 'Request seconds', 2]] as const).filter(([k]) => run.summary?.medians?.[k] != null).map(([k, t, d]) => <div className="tile" key={k}><b>{num(run.summary.medians[k], d)}</b><span>{t}, median</span></div>)}
        {run.gpu_mode === 'cloud' && <><div className="tile"><b>{Format_Cost(run)}</b><span>Cost, US dollars</span></div><div className="tile"><b>{run.summary?.cost?.input_tokens ?? 'unknown'}</b><span>Input tokens, including cached</span></div><div className="tile"><b>{run.summary?.cost?.output_tokens ?? 'unknown'}</b><span>Output tokens, including reasoning</span></div></>}
        {quality.map(q => <div className="tile" key={q.set_name}><b>{Format_QualityScore(q.percent, q.extra)}</b><span>{q.set_name}</span></div>)}
      </div>}
      <dl className="facts">
        <dt>Kind</dt><dd>{run.kind}</dd><dt>Host</dt><dd>{run.host_name ?? 'n/a'}</dd><dt>Engine</dt><dd>{run.engine} {run.engine_version?.slice(0, 12)}</dd>
        <dt>GPUs</dt><dd>{run.gpu_mode ?? 'n/a'}</dd><dt>Context reserved</dt><dd>{run.context ?? 'n/a'}</dd><dt>Prompt (measured)</dt><dd>{run.prompt_tokens ?? 'n/a'} tokens</dd>
        {run.settings?.set_title && <><dt>Benchmark</dt><dd>{run.settings.set_title}</dd></>}
        {run.kind === 'quality' && run.settings?.thinking && <><dt>Thinking</dt><dd>{run.settings.thinking}{run.settings.thinking_note && <div className="muted">{run.settings.thinking_note}</div>}</dd></>}
        {run.kind === 'speed' && run.settings?.fixed_length != null && <><dt>Fixed length</dt><dd>{run.settings.fixed_length}</dd></>}
        {run.kind === 'speed' && run.settings?.timing != null && <><dt>Timing</dt><dd>{run.settings.timing}</dd></>}
        <dt>Started</dt><dd>{when(run.started_at)}</dd><dt>Finished</dt><dd>{when(run.finished_at)}</dd>        <dt>Tags</dt><dd><TagChips tags={run.tags} /></dd>
      </dl>
      {run.summary?.error && <p className="error">Error: {String(run.summary.error)}</p>}
      {interruptedQuality && <p>Answered {run.summary?.answered ?? measured.length}{run.summary?.requested_total != null && ` of ${run.summary.requested_total}`} questions.</p>}
      {run.kind === 'quality' && templateCheck && <div className="panel">
        <h2>Template check</h2>
        <dl className="facts">
          <dt>Overall</dt><dd>{templateCheck.ok ? 'Pass' : 'Fail'}</dd>
          <dt>Tools</dt><dd>{templateCheck.tools ? 'Pass' : 'Fail'}</dd>
          <dt>Rendering</dt><dd>{templateCheck.rendering || 'n/a'}</dd>
        </dl>
        {!!templateCheck.probes?.length && <div className="scroll"><table className="stack">
          <thead><tr><th scope="col">Probe</th><th scope="col">Result</th><th scope="col">Detail</th></tr></thead>
          <tbody>{templateCheck.probes.map(probe => <tr key={probe.name}>
            <td data-label="Probe">{probe.name}</td><td data-label="Result">{probe.ok ? 'Pass' : 'Fail'}</td><td className="wide" data-label="Detail">{probe.detail || 'n/a'}</td>
          </tr>)}</tbody>
        </table></div>}
      </div>}
      {outages.length > 0 && <div className="notice-box" role="note"><strong>Outage during this run.</strong> {outages.map(o => <span key={o.id}>From {when(o.started_at)} {o.ended_at ? `to ${when(o.ended_at)}` : '(still down)'}{o.cycles ? `, power cycled ${o.cycles} time${o.cycles > 1 ? 's' : ''}` : ''}. </span>)}</div>}
      {run.settings?.concurrency?.models && run.settings.concurrency.models > 1 && <div className="notice-box" role="alert"><strong>Shared-load result.</strong> {run.settings.concurrency.models} models ran at the same time on this machine: {run.engine} {run.model_family || run.family || run.model || 'Unnamed model'}{run.settings.concurrency.peers ? ', ' + run.settings.concurrency.peers.map((p: { engine: string; model: string }) => `${p.engine}/${p.model}`).join(', ') : ''}. Speed here is not comparable with a solo run of the same model because the models shared GPU time, memory bandwidth and power.{run.settings.concurrency.group ? <> <Link to={`/runs?shared=${encodeURIComponent(run.settings.concurrency.group)}`}>View runs in this concurrent group</Link></> : ''}</div>}

      {run.kind === 'speed' && <section className="panel">
        <h2>Quality tests for this model</h2>
        {relatedQuality.length === 0 ? <p>{qualityMessage || 'No displayable quality score for this setup.'}</p> :
          <div className="scroll"><table>
            <thead><tr><th>Quality run</th><th>Engine</th><th>GPU setup</th><th>Thinking</th><th>Test version</th><th>Differences</th><th>Finished</th></tr></thead>
            <tbody>{relatedQuality.map(source => <tr key={`${source.run_id}/${source.set_name}`}>
              <td><Show_QualityRun source={source} /><div>{num(source.percent, 1)}% · {source.question_count} questions</div></td>
              <td>{source.engine || 'Unrecorded'}</td><td>{source.gpu_mode || 'Unrecorded'}</td><td>{source.thinking}</td>
              <td><code title={source.method_id}>{source.method_id.slice(0, 8)}</code></td>
              <td>{source.differences.join(', ') || 'Matches recorded settings'}</td><td>{when(source.finished_at)}</td>
            </tr>)}</tbody>
          </table></div>}
      </section>}

      {(hasResult || run.status === 'running') && measured.length > 0 && (
        <div className="panel">
          <h2>Statistics over {measured.length} requests{failed.length ? ` (${failed.length} failed, not included)` : ''}</h2>
          <div className="scroll"><table className="stats">
            <thead><tr><th>Metric</th>{COLS.map(c => <th key={c} className="r">{c}</th>)}</tr></thead>
            <tbody>{ROWS.map(([k, t, d]) => { const s = stats[k]; return s ? <tr key={k}><td>{t}</td>{COLS.map(c => <td key={c} className="r">{num(s[c], d)}</td>)}</tr> : null })}</tbody>
          </table></div>
          {run.summary?.output_token_throughput != null && <p>Output token throughput {num(run.summary.output_token_throughput, 2)} tokens/s, request throughput {num(run.summary.request_throughput, 2)} requests/s, {run.summary.request_count} requests in {duration(run.summary.duration_s)}.</p>}
          <h3>Request latency distribution</h3>
          <Histogram values={measured.map(s => s.latency_ms).filter((v): v is number => v != null)} unit="ms" />
        </div>
      )}
      {quality.length > 0 && (
        <div className="panel"><h2>Quality</h2>
          <table><thead><tr><th>Set</th><th className="r">Correct</th><th className="r">Total</th><th className="r">Percent</th></tr></thead>
            <tbody>{quality.map(q => <tr key={q.set_name}><td>{q.set_name}</td><td className="r">{q.correct}</td><td className="r">{q.total}</td><td className="r">{Format_QualityScore(q.percent, q.extra)}</td></tr>)}</tbody></table></div>
      )}
      <div className="panel">
        <h2>Hardware and settings</h2>
        <div className="two">
          <div><h3>Hardware</h3>
            <ul className="plain">
              {(hw.gpus ?? []).map((g: any) => <li key={g.uuid ?? g.index}>GPU {g.index}: {g.name}{g.vram_mib ? `, ${(g.vram_mib / 1024).toFixed(0)} GB` : g.unified_memory ? ', unified memory' : ''}{g.driver ? `, driver ${g.driver}` : ''}</li>)}
              {hw.cpu?.model && <li>CPU: {hw.cpu.model}{hw.cpu.threads ? `, ${hw.cpu.threads} threads` : ''}</li>}
              {hw.memory_total_kib && <li>Memory: {(hw.memory_total_kib / 1048576).toFixed(0)} GB</li>}
              {(hw.dimms ?? []).map((d: any) => <li key={d.slot}>DIMM {d.slot}: {d.size} {d.manufacturer} {d.part_number} at {d.configured_speed ?? d.rated_speed}</li>)}
              {hw.configured_memory_speeds && <li>Memory speeds: {hw.configured_memory_speeds.join(', ')}</li>}
              {hw.board && <li>Board: {hw.board.board_vendor} {hw.board.board_name}</li>}
              {osRelease && <li>OS: {osRelease} {hw.kernel ? `(kernel ${hw.kernel})` : ''}</li>}
              {hw.xmp_baseline && <li>XMP: {hw.xmp_baseline}</li>}
              {hw.tuning && <li>Tuning: {hw.tuning}</li>}
            </ul></div>
          <div><h3>Settings</h3><pre className="code">{JSON.stringify(run.settings, null, 2)}</pre></div>
        </div>
      </div>
      {telemetryRows.size > 0 && <div className="panel">
        <h2>Telemetry summary</h2>
        <dl className="facts">
          {[...telemetryRows].map(([name, reading]) => <Fragment key={name}><dt>{name}</dt><dd>{reading}</dd></Fragment>)}
        </dl>
      </div>}
      {(tel.data?.total ?? 0) > 0 && (
        <div className="panel"><h2>Telemetry during the run {run.status === 'running' && <span className="live-tag">live</span>}</h2>
          <h3>GPU power (W)</h3><LineChart yLabel="watts" time series={devices.map(d => toSeries(d, group('power_w', x => x === d)))} />
          <h3>GPU temperature (°C)</h3><LineChart yLabel="°C" time series={devices.map(d => toSeries(d, group('temp_c', x => x === d)))} />
          {cpuTemperature.length > 0 && <><h3>CPU package temperature (°C)</h3><LineChart yLabel="°C" time series={[toSeries('cpu', cpuTemperature)]} /></>}
          {group('package_power_w', d => d === 'cpu').length > 0 && <><h3>CPU package power (W)</h3><LineChart yLabel="watts" time series={[toSeries('cpu', group('package_power_w', d => d === 'cpu'))]} /></>}
        </div>
      )}
      <button type="button" onClick={() => setShowSamples(s => !s)} aria-expanded={showSamples}>{showSamples ? 'Hide' : 'Show'} the {samples.length} raw requests</button>
      {showSamples && <div className="scroll"><table><thead><tr>
        <th>#</th><th>Phase</th><th>OK</th><th className="r">Prompt</th><th className="r">Output</th>
        {showNeedleDepth && <><th className="r">Needle depth</th><th>Answer correct</th></>}
        <th className="r">TTFT ms</th><th className="r">Latency ms</th><th className="r">Prefill</th><th className="r">Decode</th><th>Error</th>
      </tr></thead><tbody>{samples.map(s => <tr key={s.id}>
        <td>{s.seq}</td><td>{s.phase}</td><td>{s.ok ? 'yes' : 'no'}</td><td className="r">{s.prompt_tokens ?? ''}</td><td className="r">{s.output_tokens ?? ''}</td>
        {showNeedleDepth && <><td className="r">{s.extra?.needle_depth_percent == null ? '' : `${s.extra.needle_depth_percent}%`}</td>
          <td>{s.ok && typeof s.extra?.correct === 'boolean' ? (s.extra.correct ? 'yes' : 'no') : ''}</td></>}
        <td className="r">{num(s.ttft_ms, 1)}</td><td className="r">{num(s.latency_ms, 1)}</td><td className="r">{num(s.prefill_tps, 1)}</td><td className="r">{num(s.decode_tps, 1)}</td><td>{s.error}</td>
      </tr>)}</tbody></table></div>}
    </section>
  )
}
