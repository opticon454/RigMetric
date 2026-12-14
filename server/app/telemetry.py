"""Prepare recorded run telemetry for charts and full-data summaries."""
from collections import defaultdict


def Thin_Telemetry(rows, max_points):
    """Keep each device and metric series when the point budget permits."""
    if len(rows) <= max_points:
        return rows

    series = defaultdict(list)
    for row in rows:
        series[row['device'], row['metric']].append(row)

    kept = list(series.values())[:max_points]
    extra_budget = max_points - len(kept)
    extra_readings = len(rows) - len(kept)
    points = []
    seen_extra_readings = allocated = 0
    for readings in kept:
        # Reserve one reading per series, then divide the remaining budget proportionally.
        seen_extra_readings += len(readings) - 1
        cumulative_budget = seen_extra_readings * extra_budget // extra_readings
        count = 1 + cumulative_budget - allocated
        allocated = cumulative_budget
        if count == 1:
            points.append(readings[-1])
        else:
            points.extend(readings[i * (len(readings) - 1) // (count - 1)] for i in range(count))
    return sorted(points, key=lambda row: row['ts'])


# NVIDIA NVML clock event bits. Idle, application and display clock settings are left out.
THROTTLE_REASONS = {
    0x04: 'Power cap',
    0x08: 'Hardware slowdown',
    0x10: 'Sync boost',
    0x20: 'Software thermal slowdown',
    0x40: 'Hardware thermal slowdown',
    0x80: 'Hardware power brake',
}
THROTTLE_MASK = sum(THROTTLE_REASONS)
VALID_MASK = 't.value BETWEEN 0 AND 9007199254740991 AND t.value = trunc(t.value)'

# r is the recorded run, t is the telemetry row. Campaign runs may only record the GPU names.
GPU_SELECTED = """t.device ~ '^gpu[0-9]+$' AND r.gpu_mode IS DISTINCT FROM 'cloud'
    AND CASE WHEN jsonb_typeof(r.settings #> '{gpus,indexes}') = 'array'
                  AND r.settings #> '{gpus,indexes}' <> '[]'::jsonb
        THEN EXISTS (SELECT 1 FROM jsonb_array_elements_text(r.settings #> '{gpus,indexes}') AS gpu(idx)
                     WHERE t.device = 'gpu' || gpu.idx)
        WHEN lower(r.gpu_mode) IN ('cpu', 'cpu-only', 'no gpu') THEN false
        ELSE COALESCE((
            SELECT bool_or(t.device = 'gpu' || (gpu->>'index'))
            FROM jsonb_array_elements(CASE WHEN jsonb_typeof(r.hardware->'gpus') = 'array'
                                          THEN r.hardware->'gpus' ELSE '[]'::jsonb END) AS inventory(gpu)
            WHERE regexp_replace(lower(gpu->>'name'), '^(nvidia )?(geforce )?', '')
                = ANY(regexp_split_to_array(regexp_replace(lower(r.gpu_mode), '(nvidia |geforce )', '', 'g'),
                                             ' *[+] *'))
        ), true) END"""

THROTTLED_RUN = f"""EXISTS (
    SELECT 1 FROM telemetry t WHERE t.run_id = r.id AND t.metric = 'throttle_reasons'
      AND ({GPU_SELECTED})
      AND CASE WHEN {VALID_MASK} THEN (t.value::bigint & {THROTTLE_MASK}) <> 0 ELSE false END
)"""



async def Test_LiveThrottle(conn, run_id, samples):
    """True when an incoming telemetry batch carries a recognised slowdown and the run's selected GPUs have recorded one."""
    def known(value):
        return isinstance(value, (int, float)) and 0 <= value <= 9007199254740991 and value == int(value) and int(value) & THROTTLE_MASK
    if not run_id or not any(s.get('metric') == 'throttle_reasons' and known(s.get('value')) for s in samples):
        return False
    row = await (await conn.execute(f'SELECT {THROTTLED_RUN} AS throttled FROM runs r WHERE r.id = %s', (run_id,))).fetchone()
    return bool(row and row['throttled'])


GPU_STATS = {
    'clock_sm_mhz': ('median', 'min'),
    'clock_mem_mhz': ('median',),
    'temp_c': ('max',),
    'power_w': ('median',),
    'fan_pct': ('median', 'max'),
}
CPU_STATS = {
    'avg_clock_mhz': ('median',),
    'max_clock_mhz': ('median',),
    'package_power_w': ('median',),
    'package_temp_c': ('max',),
    'fan_rpm': ('median', 'max'),
}


async def Get_TelemetrySummary(conn, run_id):
    rows = await (await conn.execute(
        f"""SELECT t.device, t.metric,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY t.value) FILTER (WHERE t.metric <> 'throttle_reasons') AS median,
                   min(t.value) AS min, max(t.value) AS max,
                   bit_or(CASE WHEN t.metric = 'throttle_reasons' AND {VALID_MASK} THEN t.value::bigint END) AS mask
            FROM telemetry t
            JOIN runs r ON r.id = t.run_id
            WHERE r.id = %s AND t.value > '-Infinity'::float8 AND t.value < 'Infinity'::float8
              AND ((t.metric = ANY(%s) AND ({GPU_SELECTED}))
                   OR (t.device = 'cpu' AND t.metric = ANY(%s))
                   OR (t.device = 'fans' AND right(t.metric, 4) = '_rpm')
                   OR (t.device = 'system' AND t.metric = 'fan_rpm'))
            GROUP BY t.device, t.metric ORDER BY t.device, t.metric""",
        (run_id, [*GPU_STATS, 'throttle_reasons'], list(CPU_STATS)))).fetchall()

    gpus, cpu, fans = defaultdict(dict), {}, {}
    for row in rows:
        device, metric = row['device'], row['metric']
        if device == 'system':
            fans['system_fan_rpm'] = row['max']
        elif device == 'fans':
            fans[metric] = row['max']
        elif metric == 'throttle_reasons':
            if row['mask'] is not None:
                gpus[device][metric] = [reason for bit, reason in THROTTLE_REASONS.items() if row['mask'] & bit]
        else:
            target, stats = (cpu, CPU_STATS) if device == 'cpu' else (gpus[device], GPU_STATS)
            for stat in stats[metric]:
                target[f'{stat}_{metric}'] = row[stat]
    return {'gpus': dict(gpus), 'cpu': cpu, 'fans': fans,
            'throttled': any(gpu.get('throttle_reasons') for gpu in gpus.values())}
