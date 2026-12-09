import type { Run } from './api'
import { num } from './format'

export function Get_TelemetryRows(run: Run): Map<string, string> {
  const rows = new Map<string, string>()
  const summary = run.telemetry_summary
  if (!summary) return rows

  const add = (label: string, value: number | undefined, unit: string) => {
    if (value != null) rows.set(label, num(value, unit === ' W' || unit === ' °C' ? 1 : 0) + unit)
  }
  for (const [device, gpu] of Object.entries(summary.gpus)) {
    const label = 'GPU ' + device.slice(3)
    add(label + ' median core clock', gpu.median_clock_sm_mhz, ' MHz')
    add(label + ' lowest core clock', gpu.min_clock_sm_mhz, ' MHz')
    add(label + ' median memory clock', gpu.median_clock_mem_mhz, ' MHz')
    add(label + ' highest temperature', gpu.max_temp_c, ' °C')
    add(label + ' median power', gpu.median_power_w, ' W')
    add(label + ' median fan speed', gpu.median_fan_pct, '%')
    add(label + ' highest fan speed', gpu.max_fan_pct, '%')
    if (gpu.throttle_reasons) rows.set(label + ' throttling', gpu.throttle_reasons.join(', ') || 'None recorded')
  }
  add('CPU median average clock', summary.cpu.median_avg_clock_mhz, ' MHz')
  add('CPU median highest-core clock', summary.cpu.median_max_clock_mhz, ' MHz')
  add('CPU highest package temperature', summary.cpu.max_package_temp_c, ' °C')
  const powerLabel = 'CPU median package power'
  add(powerLabel, summary.cpu.median_package_power_w, ' W')
  if (!rows.has(powerLabel) && (run.gpu_mode === 'GB10' ||
    (Array.isArray(run.hardware?.gpus) && run.hardware.gpus.some(gpu => gpu?.name === 'NVIDIA GB10')))) {
    rows.set(powerLabel, 'not available on this hardware')
  }
  add('CPU median fan speed', summary.cpu.median_fan_rpm, ' RPM')
  add('CPU highest fan speed', summary.cpu.max_fan_rpm, ' RPM')
  for (const [fan, value] of Object.entries(summary.fans)) {
    const name = fan === 'system_fan_rpm' ? 'System fan' : fan.replace(/_rpm$/, '').replaceAll('_', ' ')
    add(name + ' highest speed', value, ' RPM')
  }
  return rows
}
