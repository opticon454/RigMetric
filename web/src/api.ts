// Thin fetch wrapper. Sign-in is a cookie the browser sends by itself; changes carry X-RigMetric-Client, which a cross-site form cannot add.

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}

export async function api<T = any>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.method && init.method !== 'GET') headers.set('X-RigMetric-Client', 'web')
  let body = init.body
  if (init.json !== undefined) { headers.set('Content-Type', 'application/json'); body = JSON.stringify(init.json) }
  const res = await fetch(path, { ...init, headers, body, credentials: 'same-origin' })
  if (res.status === 204) return undefined as T
  const text = await res.text()
  let data: any = text
  try { data = text ? JSON.parse(text) : undefined } catch { /* leave as text */ }
  if (!res.ok) {
    const detail = typeof data === 'object' && data?.detail ? (Array.isArray(data.detail) ? data.detail.join('; ') : String(data.detail)) : String(data || res.statusText)
    throw new ApiError(res.status, detail)
  }
  return data as T
}

export function qs(params: Record<string, string | number | undefined | null>): string {
  const u = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') u.set(k, String(v))
  const s = u.toString()
  return s ? `?${s}` : ''
}

export interface Run {
  id: string; kind: string; test?: string; status: string; source: string; host_name: string | null; host_id?: string | null; engine: string | null; engine_version: string | null
  family: string | null; model: string | null; quantisation: string | null; gpu_mode: string | null; context: number | null; prompt_tokens: number | null
  tags: string[]; started_at: string | null; finished_at: string | null; summary: Record<string, any> & { validity?: { status: string; reasons?: string[] | null } }; job_id: string | null; legacy: boolean
  exclusion_reason?: string | null; note?: string | null; size?: number | null; score?: number | null; method_id?: string | null; thinking?: Thinking; sample_count?: number
  telemetry_summary?: TelemetrySummary; throttled?: boolean
  hardware?: { gpus?: { name?: string }[] }
  model_family?: string; model_series?: string; concurrent_models?: number; concurrent_group?: string
}
export interface TelemetrySummary {
  gpus: Record<string, {
    median_clock_sm_mhz?: number; min_clock_sm_mhz?: number; median_clock_mem_mhz?: number
    max_temp_c?: number; median_power_w?: number; median_fan_pct?: number; max_fan_pct?: number; throttle_reasons?: string[]
  }>
  cpu: {
    median_avg_clock_mhz?: number; median_max_clock_mhz?: number; median_fan_rpm?: number; max_fan_rpm?: number
    median_package_power_w?: number; max_package_temp_c?: number
  }
  fans: Record<string, number>
  throttled: boolean
}
export interface QualityHost { id: string; name: string; quality_results: number }

export type Thinking = 'off' | 'on'
export const QUALITY_SETS: Record<string, string> = {
  tools: 'Tool calling',
  instructions: 'Instruction following',
  coding: 'Coding',
  reasoning: 'Reasoning',
  longcontext: 'Long context',
  needle: 'Long-context needle',
}
export type Interval = [number, number]
type Verdict = 'a better' | 'b better' | 'equivalent' | 'too close to call'
type Incomparable = { verdict: 'not comparable'; reason: string }
interface PairedCounts {
  questions: number; both_right: number; only_a: number; only_b: number; both_wrong: number; margin: Interval
}
type PairedComparison = PairedCounts & ({ odds_ratio: number; ci95: Interval; verdict: Verdict } | Incomparable)
type SpeedComparison = { samples_a: number; samples_b: number; margin: Interval }
  & ({ ratio: number; ci95: Interval; verdict: Verdict } | Incomparable)
export type RunComparison = { note?: string } & (
  | ({ kind: 'quality'; method_id: string; thinking: Thinking } & PairedComparison)
  | ({ kind: 'speed'; hardware: string } & SpeedComparison)
  | ({ kind?: undefined } & Incomparable)
)

export interface ReplyCounts { truncated?: number | null; unreadable?: number | null }
export interface QualityScore { set_name: string; correct: number; total: number; percent: number | null; extra?: ReplyCounts | null }
export interface Standings {
  machines: Pick<QualityHost, 'id' | 'name'>[]
  set: string; thinking: Thinking; method_id: string | null; other_versions: number; note?: string; public_set_label?: string; set_title?: string
  rows: {
    id: string; family: string | null; quantisation: string | null; engine: string | null; host_name: string | null; gpu_mode: string | null
    rank: number; context: number | null; engine_version: string | null; correct: number; total: number; percent: number; ci95: Interval | null; finished_at: string | null
    truncated?: number | null; unreadable?: number | null
    versus_best: { verdict: 'best' } | PairedComparison
  }[]
}
export interface RunSettings extends Record<string, any> {
  thinking?: Thinking; thinking_requested?: Thinking; thinking_note?: string; set_title?: string
  template_check?: {
    ok: boolean; tools: boolean; thinking_off: boolean; thinking: boolean; rendering: string
    probes: { name: string; ok: boolean; detail?: string }[] | null
    problems?: string[]
  }
  fixed_length?: string; timing?: string
}
export interface Summary { count: number; avg: number; min: number; max: number; p99: number; p90: number; p50: number; std: number }
export interface Point { host?: string; cloud?: boolean; family: string; quantisation: string; tps: number; quality?: number; runs: number; machines: number; setups?: { host: string; gpus: string }[]; memory_gb: number | null; bucket: string; tags: string[]; frontier_rank?: number; quality_runs?: number; quality_sets?: number; run_id?: string | null }
export interface QualitySource {
  run_id: string; set_name: string; engine: string | null; engine_version: string | null; context: number | null; gpu_mode: string; quantisation: string | null
  thinking: Thinking; method_id: string; question_count: number; percent: number; finished_at: string | null
}
export interface RelatedQuality {
  reason: 'direct' | 'other_setup' | 'other_gpu' | 'other_version' | 'other_thinking' | 'other_quantisation' | 'insufficient_sets' | 'other_test' | 'excluded' | 'ineligible' | 'invalid' | 'not_tested'
  differences?: string[]
  sources: QualitySource[]
  score?: number; sets?: number; runs?: number
}
export interface TradeoffMember {
  host: string; gpus: string; tps: number; quality?: number; runs: number
  quality_engines?: (string | null)[]
  speed_runs: { id: string; tps: number; engine: string | null; finished_at: string | null }[]
}
export interface TradeoffPoint extends Point { point_id: string; run_id: string; members: TradeoffMember[]; rankable?: boolean; context?: number | null; engine_version?: string | null; speculation?: string | null; related_quality?: RelatedQuality }
export interface Tradeoff { host?: Pick<QualityHost, 'id' | 'name'>; machines?: Pick<QualityHost, 'id' | 'name'>[]; points: TradeoffPoint[]; unscored: TradeoffPoint[]; frontier: TradeoffPoint[]; cards: { title: string; point: TradeoffPoint }[]; sets: string[]; footnote: string; min_sets?: number; shared_excluded?: number; thinking: Thinking; methods: Record<string, string>; other_versions: number }
export interface Host {
  id: string; name: string; os: string | null; arch: string | null; status: string; last_seen: string | null; hardware: Record<string, any>
  effective_recovery?: { power: import('./components/HostRecovery').PowerSettings; watchdog: import('./components/HostRecovery').WatchdogSettings }
  profile: Record<string, any>; queued: number; running_job: string | null; in_outage: boolean; online: boolean; update_available?: boolean; latest_agent_version?: string | null
}
export interface TestDef { id: string; group: string; title: string; description: string; needs: string[]; params: Record<string, any> }
export interface Job {
  id: string; host_id: string; host: string; plan: string | null; status: string; reason: string | null; trigger: string; steps: any[]
  engines: string | null; models: string | null; gpus?: string; contexts?: number[]; user_name?: string
  progress: Record<string, any>; queued_at: string; started_at: string | null; finished_at: string | null; created_by_id?: string | null; created_by?: string | null
}

export type Role = 'viewer' | 'operator' | 'admin'
export interface Me { username: string; display_name: string; role: Role; via: string; must_change_password: boolean; scope?: 'system' | 'user'; multi_user: boolean; mode: 'multi' | 'shared' | 'open' | 'off' }
export interface AuthStatus { auth: 'on' | 'off'; mode: 'multi' | 'shared' | 'open' | 'off'; setup_required: boolean }
export interface UserRow { id: string; username: string; display_name: string; role: Role; disabled: boolean; must_change_password: boolean; created_at: string; last_login: string | null }
export const RANK: Record<Role, number> = { viewer: 1, operator: 2, admin: 3 }

export interface CloudEstimate { cloud: boolean; min_usd: string | null; max_usd: string | null; note: string; steps: { provider: string; model: string; requests: number; assumptions: string; budget_enabled: boolean }[] }
