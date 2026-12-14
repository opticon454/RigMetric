import type { Interval, ReplyCounts } from './api'

export const num = (v: number | null | undefined, digits = 1): string =>
  v === null || v === undefined || Number.isNaN(v) ? 'n/a' : v.toLocaleString('en-AU', { minimumFractionDigits: digits, maximumFractionDigits: digits })

export function Format_QualityScore(percent: number | null | undefined, counts?: ReplyCounts | null) {
  if (percent == null) return 'n/a'
  const notes = []
  if (counts?.truncated) notes.push(`${num(counts.truncated, 0)} cut off`)
  if (counts?.unreadable != null) notes.push(`${num(counts.unreadable, 0)} unreadable`)
  return `${num(percent, 1)}%${notes.length ? ` (${notes.join(', ')})` : ''}`
}

export const Format_Interval = ([low, high]: Interval, digits = 2, unit = '') =>
  `95% interval ${num(low, digits)}${unit} to ${num(high, digits)}${unit}`

export const when = (iso: string | null | undefined): string => {
  if (!iso) return 'n/a'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? 'n/a' : d.toLocaleString('en-AU', { dateStyle: 'medium', timeStyle: 'short' })
}

export const duration = (seconds: number | null | undefined): string => {
  if (seconds === null || seconds === undefined) return 'n/a'
  if (seconds < 90) return `${Math.round(seconds)} s`
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`
  return `${(seconds / 3600).toFixed(1)} h`
}

export const label = (...parts: (string | null | undefined)[]) => parts.filter(Boolean).join(' ')

export function Format_OSRelease(value: unknown): string {
  if (typeof value === 'string') return value
  if (!value || typeof value !== 'object') return ''
  const release = value as Record<string, unknown>
  return typeof release.PRETTY_NAME === 'string' ? release.PRETTY_NAME : [release.NAME, release.VERSION].filter(part => typeof part === 'string').join(' ')
}

export function Format_Cost(run: { gpu_mode?: string | null; summary?: Record<string, any> }): string {
  if (run.gpu_mode !== 'cloud') return ''
  const cost = run.summary?.cost
  if (cost?.usd == null) return cost?.price_set ? 'cost unknown' : 'no price set'
  return `US$${Number(cost.usd).toFixed(6)}`
}


export function Format_Estimate(estimate: { min_usd: string | null; max_usd: string | null }): string {
  return estimate.min_usd == null || estimate.max_usd == null ? 'no price set; cost is unknown' : `US$${Number(estimate.min_usd).toFixed(6)} to US$${Number(estimate.max_usd).toFixed(6)}`
}
