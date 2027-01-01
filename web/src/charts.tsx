import { useId, useMemo, useRef, useState } from 'react'
import { num } from './format'
import type { TradeoffPoint } from './api'
import { Get_QualityEngineNote, Get_TradeQualityLabel, Show_QualitySources } from './components/Show-RelatedQuality'

const W = 900, H = 460, M = { l: 54, r: 18, t: 18, b: 46 }

function logTicks(min: number, max: number): number[] {
  const out: number[] = []
  for (let p = Math.floor(Math.log10(min)); p <= Math.ceil(Math.log10(max)); p++) for (const m of [1, 2, 5]) { const v = m * 10 ** p; if (v >= min && v <= max) out.push(v) }
  return out
}

interface ScatterProps { points: TradeoffPoint[]; unscored?: TradeoffPoint[]; frontier: TradeoffPoint[]; slowBelow?: number; newKeys?: Set<string>; onPick: (p: TradeoffPoint) => void }
export const pointKey = (p: TradeoffPoint) => p.point_id

/** Quality against speed. Log x axis, dot size = number of runs, green Pareto frontier with numbered points. Every dot is keyboard focusable. */
export function Scatter({ points, unscored = [], frontier, slowBelow = 20, newKeys, onPick }: ScatterProps) {
  const [hoverKey, setHoverKey] = useState<string | null>(null)
  const [focusKey, setFocusKey] = useState<string | null>(null)
  const id = useId()
  const tooltip = useRef<HTMLDivElement>(null)
  const all = [...points, ...unscored]
  const hover = all.find(p => pointKey(p) === hoverKey)
  const focused = all.find(p => pointKey(p) === focusKey)
  const hoverSources = hover?.quality === undefined ? hover?.related_quality?.sources ?? [] : []
  const relatedKeys = new Set(unscored.filter(p => p.related_quality?.sources.length).map(pointKey))
  const relatedCount = relatedKeys.size, untestedCount = unscored.length - relatedCount
  const lanes = [
    ...(relatedCount ? [{ label: 'Related quality available', count: relatedCount }] : []),
    ...(untestedCount ? [{ label: 'No quality test recorded', count: untestedCount }] : []),
  ]
  const lane = lanes.length * 44, bottom = H - M.b + lane
  const xs = all.map(p => p.tps)
  const xmin = Math.max(1, Math.min(5, ...(xs.length ? xs : [5])) * 0.9), xmax = Math.max(50, ...(xs.length ? xs : [50])) * 1.15
  const x = (v: number) => M.l + ((Math.log10(v) - Math.log10(xmin)) / (Math.log10(xmax) - Math.log10(xmin))) * (W - M.l - M.r)
  const y = (v: number) => M.t + (1 - v / 100) * (H - M.t - M.b)
  const dotY = (p: TradeoffPoint) => {
    const quality = p.quality
    if (quality !== undefined) return y(quality)
    return H - M.b + 30 + (relatedCount && !relatedKeys.has(pointKey(p)) ? 44 : 0)
  }
  const maxRuns = Math.max(1, ...all.map(p => p.runs))
  const radius = (p: TradeoffPoint) => 4 + 9 * Math.sqrt(p.runs / maxRuns)
  const ticks = useMemo(() => logTicks(xmin, xmax), [xmin, xmax])
  const front = [...frontier].sort((a, b) => a.tps - b.tps)
  const rank = new Map(frontier.map(p => [pointKey(p), p.frontier_rank]))
  return (
    <div className="chart-wrap" onMouseLeave={() => setHoverKey(focusKey)} onBlur={e => {
      if (!e.currentTarget.contains(e.relatedTarget)) { setFocusKey(null); setHoverKey(null) }
    }}>
      <svg viewBox={`0 0 ${W} ${H + lane}`} role="group" aria-labelledby={`${id}-t`} className="chart">
        <title id={`${id}-t`}>Quality against speed. Each marker shows one run or a group of speed runs. Faster and better is towards the top right.</title>
        {x(slowBelow) > M.l && <rect x={M.l} y={M.t} width={Math.min(x(slowBelow), W - M.r) - M.l} height={H - M.t - M.b} className="slow-zone" />}
        {[0, 20, 40, 60, 80, 100].map(v => <g key={v}><line x1={M.l} x2={W - M.r} y1={y(v)} y2={y(v)} className="grid" /><text x={M.l - 8} y={y(v) + 4} textAnchor="end" className="tick">{v}</text></g>)}
        {ticks.map(v => <g key={v}><line x1={x(v)} x2={x(v)} y1={M.t} y2={bottom} className="grid" /><text x={x(v)} y={bottom + 18} textAnchor="middle" className="tick">{v}</text></g>)}
        <text x={(W + M.l) / 2} y={H + lane - 8} textAnchor="middle" className="axis">tokens per second (log scale)</text>
        <text transform={`translate(14 ${H / 2}) rotate(-90)`} textAnchor="middle" className="axis">quality</text>
        <text x={M.l + 8} y={H - M.b - 8} className="zone-label">below {slowBelow} tokens/s: slower than you read</text>
        {front.length > 1 && <polyline points={front.map(p => `${x(p.tps)},${y(p.quality ?? 0)}`).join(' ')} className="frontier" fill="none" />}
        {lanes.map(({ label, count }, i) => {
          const top = H - M.b + i * 44
          return <g key={label}>
            <line x1={M.l} x2={W - M.r} y1={top + 4} y2={top + 4} className="grid" />
            <text x={M.l + 8} y={top + 16} className="tick">{label} ({count})</text>
          </g>
        })}
        {all.map(p => {
          const k = pointKey(p), r = rank.get(k)
          const linked = p.related_quality?.reason === 'other_gpu', cx = x(p.tps), cy = dotY(p), size = radius(p)
          return (
            <g key={k} tabIndex={0} role="button" aria-haspopup={p.runs > 1 ? 'dialog' : undefined}
              aria-label={`${p.family} ${p.quantisation}${p.host ? ` on ${p.host}` : ''}: ${p.members.map(m => m.gpus).join(', ')}, ${num(p.tps, 1)} tokens per second, ${Get_TradeQualityLabel(p)}, ${p.runs} speed ${p.runs === 1 ? 'run' : 'runs'}`}
              aria-keyshortcuts={p.quality === undefined && p.related_quality?.sources.length ? 'ArrowDown' : undefined}
              onMouseEnter={() => setHoverKey(k)}
              onFocus={() => { setFocusKey(k); setHoverKey(k) }}
              onClick={e => { e.currentTarget.focus(); onPick(p) }}
              onKeyDown={e => {
                if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(p) }
                if (e.key === 'ArrowDown') {
                  const link = tooltip.current?.querySelector('a')
                  if (link) { e.preventDefault(); link.focus() }
                }
              }}
              className={`dot ${r ? 'on-frontier' : ''} ${linked ? 'related-score' : p.quality === undefined ? 'unscored' : ''} ${newKeys?.has(k) ? 'fresh' : ''}`}>
              {linked ? <polygon points={`${cx},${cy - size} ${cx + size},${cy} ${cx},${cy + size} ${cx - size},${cy}`} />
                : <circle cx={cx} cy={cy} r={size} />}
              {r && <><circle cx={cx + size + 4} cy={cy - size - 4} r={9} className="badge" /><text x={cx + size + 4} y={cy - size - 1} textAnchor="middle" className="badge-text">{r}</text></>}
            </g>
          )
        })}
        {/* Keep the focus ring visible above overlapping dots without moving the buttons in the tab order. */}
        {focused && <circle cx={x(focused.tps)} cy={dotY(focused)} r={radius(focused) + 2} className="dot-focus-ring" aria-hidden="true" />}
      </svg>
      {hover && (
        <div ref={tooltip} className={`tooltip${hoverSources.length ? ' has-links' : ''}`} role="status">
          <strong>{hover.family} {hover.quantisation}{hover.host ? ` on ${hover.host}` : ''}</strong>
          {hover.members.map(m => {
            const engineNote = Get_QualityEngineNote(m)
            return <div key={m.gpus}>{m.gpus}: {num(m.tps, 1)} tokens/s{m.quality !== undefined && `, quality ${num(m.quality, 1)}`}, {m.runs} speed {m.runs === 1 ? 'run' : 'runs'}{engineNote && `, ${engineNote}`}</div>
          })}
          {hover.engine_version && <div>Engine build {hover.engine_version}</div>}
          {hover.context != null && <div>Context {num(hover.context, 0)}</div>}
          {hover.speculation && <div>Speculation {hover.speculation}</div>}
          {hover.quality === undefined && <div>{Get_TradeQualityLabel(hover)}</div>}
          {hoverSources.length > 0 && <Show_QualitySources sources={hoverSources} />}
          {hover.bucket !== 'unknown' && <div>{hover.bucket === 'Cloud' ? 'Cloud' : `GPU memory: ${hover.bucket}`}</div>}
          {hover.tags.length > 0 && <div>{hover.tags.join(', ')}</div>}
        </div>
      )}
    </div>
  )
}

export interface Series { name: string; points: { x: number; y: number }[]; dashed?: boolean }

/** Simple multi-series line chart for telemetry (x is epoch seconds) or any numeric pairs. */
export function LineChart({ series, yLabel, xLabel, time = false, logX = false }: { series: Series[]; yLabel: string; xLabel?: string; time?: boolean; logX?: boolean }) {
  const all = series.flatMap(s => s.points)
  if (all.length === 0) return <p className="muted">No data yet.</p>
  const xs = all.map(p => p.x), ys = all.map(p => p.y)
  const x0 = Math.min(...xs), x1 = Math.max(...xs) === x0 ? x0 + 1 : Math.max(...xs)
  const y0 = Math.min(0, ...ys), y1 = Math.max(...ys) === y0 ? y0 + 1 : Math.max(...ys) * 1.08
  const px = (v: number) => M.l + ((logX ? Math.log10(v) - Math.log10(x0) : v - x0) / ((logX ? Math.log10(x1) - Math.log10(x0) : x1 - x0) || 1)) * (W - M.l - M.r)
  const py = (v: number) => M.t + (1 - (v - y0) / (y1 - y0)) * (H - M.t - M.b - 140)
  const colours = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)', 'var(--c5)']
  const fmtX = (v: number) => (time ? new Date(v * 1000).toLocaleTimeString('en-AU') : num(v, 0))
  return (
    <div className="chart-wrap">
      <svg viewBox={`0 0 ${W} ${H - 120}`} className="chart" role="img" aria-label={`${yLabel} chart`}>
        {[0, 0.25, 0.5, 0.75, 1].map(f => { const v = y0 + f * (y1 - y0); return <g key={f}><line x1={M.l} x2={W - M.r} y1={py(v)} y2={py(v)} className="grid" /><text x={M.l - 8} y={py(v) + 4} textAnchor="end" className="tick">{num(v, 0)}</text></g> })}
        {[0, 0.5, 1].map(f => { const v = logX ? 10 ** (Math.log10(x0) + f * (Math.log10(x1) - Math.log10(x0))) : x0 + f * (x1 - x0); return <text key={f} x={px(v)} y={H - 140 - 2 + 38} textAnchor="middle" className="tick">{fmtX(v)}</text> })}
        {series.map((s, i) => <polyline key={s.name} fill="none" stroke={colours[i % colours.length]} strokeWidth={2} strokeDasharray={s.dashed ? '6,4' : undefined} points={s.points.map(p => `${px(p.x)},${py(p.y)}`).join(' ')} />)}
        {series.map((s, i) => s.points.length === 1 && <circle key={s.name} cx={px(s.points[0].x)} cy={py(s.points[0].y)} r={4} fill={colours[i % colours.length]} />)}
        <text transform={`translate(14 ${(H - 140) / 2}) rotate(-90)`} textAnchor="middle" className="axis">{yLabel}</text>
        {xLabel && <text x={(W + M.l) / 2} y={H - 124} textAnchor="middle" className="axis">{xLabel}</text>}
      </svg>
        <ul className="legend">{series.map((s, i) => <li key={s.name}><span className="swatch" style={{ background: colours[i % colours.length], borderBottom: s.dashed ? '2px dashed' : undefined }} />{s.name}</li>)}</ul>
    </div>
  )
}

/** Histogram of one metric across a run's samples. */
export function Histogram({ values, unit }: { values: number[]; unit: string }) {
  if (values.length < 2) return <p className="muted">Not enough samples for a histogram.</p>
  const lo = Math.min(...values), hi = Math.max(...values), bins = Math.min(12, Math.max(2, Math.min(values.length, Math.ceil(Math.sqrt(values.length)) + 1)))
  const step = (hi - lo) / bins || 1
  const counts = Array.from({ length: bins }, () => 0)
  for (const v of values) counts[Math.min(bins - 1, Math.floor((v - lo) / step))]++
  const top = Math.max(...counts)
  return (
    <svg viewBox="0 0 600 180" className="chart small" role="img" aria-label={`Histogram of ${unit}`}>
      {counts.map((c, i) => <g key={i}><rect x={30 + i * (550 / bins)} width={550 / bins - 4} y={150 - (c / top) * 130} height={(c / top) * 130} className="bar"><title>{num(lo + i * step, 1)} to {num(lo + (i + 1) * step, 1)} {unit}: {c}</title></rect></g>)}
      <text x={30} y={172} className="tick">{num(lo, 1)}</text><text x={580} y={172} textAnchor="end" className="tick">{num(hi, 1)} {unit}</text>
    </svg>
  )
}
