"""Comparisons that say how sure they are (docs/plan-measurement-accuracy.md).

Quality: two runs are compared only on the same machine and test version (method ID, which includes the thinking mode), question by question on the
questions both answered. The odds ratio of a correct answer gets a 95% interval from the paired counts (Agresti and Min's adjustment of half
a question in each cell, then the delta method on the log odds ratio), and the comparison ends as one of three verdicts: equivalent when the
interval lies within 0.8 to 1.25, better when it lies above or below 1, and too close to call otherwise.

Speed: two runs are compared only on the same hardware with the same prompt and output lengths, on the ratio of their decode rates (a 95%
interval from the log samples, Welch's t), with an equivalence margin of 10%.
"""
import math
from .Get_RunIdentity import Get_EngineKey, Get_GpuKey, Get_LoadKey, Get_MachineKey, Get_SetupKey, Get_SpeedProtocol
from .queries import Has_Result, VALID_QUALITY_SQL

import statistics

QUALITY_MARGIN = (0.8, 1.25)
SPEED_MARGIN = (0.9, 1 / 0.9)
T975 = [12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
        2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042]   # two-sided 95% t quantiles for 1 to 30 degrees of freedom


def Get_Verdict(low, high, margin):
    if margin[0] <= low and high <= margin[1]:
        return 'equivalent'
    if low > 1:
        return 'a better'
    if high < 1:
        return 'b better'
    return 'too close to call'


def Compare_Paired(a, b):
    """a and b map question number to whether the answer was right (failed requests left out). Returns the paired comparison."""
    both = sorted(set(a) & set(b))
    n11 = sum(1 for q in both if a[q] and b[q])
    n10 = sum(1 for q in both if a[q] and not b[q])
    n01 = sum(1 for q in both if not a[q] and b[q])
    n00 = len(both) - n11 - n10 - n01
    out = {'questions': len(both), 'both_right': n11, 'only_a': n10, 'only_b': n01, 'both_wrong': n00, 'margin': list(QUALITY_MARGIN)}
    if not both:
        return {**out, 'verdict': 'not comparable', 'reason': 'the runs have no answered question in common'}
    m = len(both) + 2   # half a question added to each of the four cells
    pa, pb, p11 = (n11 + n10 + 1) / m, (n11 + n01 + 1) / m, (n11 + 0.5) / m
    va, vb = pa * (1 - pa), pb * (1 - pb)
    log_or = math.log(pa / (1 - pa)) - math.log(pb / (1 - pb))
    var = 1 / (m * va) + 1 / (m * vb) - 2 * (p11 - pa * pb) / (m * va * vb)
    se = math.sqrt(max(var, 0.0))
    low, high = math.exp(log_or - 1.96 * se), math.exp(log_or + 1.96 * se)
    return {**out, 'odds_ratio': math.exp(log_or), 'ci95': [low, high], 'verdict': Get_Verdict(low, high, QUALITY_MARGIN)}


def Compare_Speed(a, b):
    """a and b are decode rates of the measured samples. Returns the ratio a/b with its interval and verdict."""
    a, b = [x for x in a if x and x > 0], [x for x in b if x and x > 0]
    out = {'samples_a': len(a), 'samples_b': len(b), 'margin': list(SPEED_MARGIN)}
    if len(a) < 2 or len(b) < 2:
        return {**out, 'verdict': 'not comparable', 'reason': 'each run needs at least two measured samples'}
    la, lb = [math.log(x) for x in a], [math.log(x) for x in b]
    sa, sb = statistics.variance(la) / len(la), statistics.variance(lb) / len(lb)
    diff, se = statistics.fmean(la) - statistics.fmean(lb), math.sqrt(sa + sb)
    df = (sa + sb) ** 2 / ((sa * sa / (len(la) - 1)) + (sb * sb / (len(lb) - 1))) if sa + sb > 0 else 30
    t = T975[min(max(int(df), 1), 30) - 1] if df < 30 else 1.96
    low, high = math.exp(diff - t * se), math.exp(diff + t * se)
    return {**out, 'ratio': math.exp(diff), 'ci95': [low, high], 'verdict': Get_Verdict(low, high, SPEED_MARGIN)}


def Get_HardwareKey(run):
    """What makes two speed results like for like: the GPUs used and the processor."""
    cpu = ((run.get('hardware') or {}).get('cpu') or {}).get('model') or ''
    return f"{run.get('gpu_mode') or 'no GPU'} | {cpu}"


async def Get_Answers(conn, run_id):
    rows = await (await conn.execute("SELECT seq, ok, extra->>'correct' AS correct FROM samples WHERE run_id = %s AND phase = 'measured'", (run_id,))).fetchall()
    return {r['seq']: r['correct'] == 'true' for r in rows if r['ok'] and r['correct'] is not None}


async def Get_Rates(conn, run_id):
    rows = await (await conn.execute("SELECT decode_tps FROM samples WHERE run_id = %s AND phase = 'measured' AND ok AND decode_tps > 0", (run_id,))).fetchall()
    return [r['decode_tps'] for r in rows]


async def Compare_Runs(conn, a, b):
    """Compares run b with run a (rows with kind, status, legacy, summary, settings, hardware, gpu_mode). Says why when they are not comparable."""
    context = {}
    if a['kind'] == b['kind'] == 'speed':
        throttled = [label for label, run in (('the first run', a), ('this run', b))
                     if (run.get('telemetry_summary') or {}).get('throttled')]
        if throttled:
            context['note'] = 'GPU throttling recorded in ' + ' and '.join(throttled) + '.'

    def No(reason):
        return {'verdict': 'not comparable', 'reason': reason, **context}
    if a.get('held') or b.get('held'):
        return No("held back until this machine's reference check passes")
    for run in (a, b):
        if not Has_Result(run):
            return No(f"a run that did not count ({run['status']}) is never compared")
        if run.get('exclusion_reason'):
            return No('excluded from comparisons: ' + run['exclusion_reason'])
        if run.get('legacy'):
            return No('legacy results are kept for reference and never compared')
    if a['kind'] != b['kind'] or a['kind'] not in ('quality', 'speed'):
        return No('only two quality runs or two speed runs can be compared')
    if a['kind'] == 'quality':
        if not a.get('host_id') or a['host_id'] != b.get('host_id'):
            return No('quality is compared only between runs from the same identified machine')
        ma, mb = (a['summary'] or {}).get('method_id'), (b['summary'] or {}).get('method_id')
        if not ma or ma != mb or any((a.get('settings') or {}).get(k) != (b.get('settings') or {}).get(k) for k in ('set', 'size')):
            return No('the runs used different test versions or thinking modes, so their questions or settings differ')
        valid = await (await conn.execute(
            f"SELECT count(*) AS n FROM runs r WHERE r.id = ANY(%s) AND {VALID_QUALITY_SQL}", (list({a['id'], b['id']}),))).fetchone()
        if valid['n'] != len({a['id'], b['id']}):
            return No('a run exceeded the request failure limit')
        return {'kind': 'quality', 'method_id': ma, 'thinking': (a['summary'] or {}).get('thinking', 'off'),
                **Compare_Paired(await Get_Answers(conn, a['id']), await Get_Answers(conn, b['id']))}
    if (Get_MachineKey(a), Get_GpuKey(a)) != (Get_MachineKey(b), Get_GpuKey(b)) or Get_HardwareKey(a).split(' | ')[-1] != Get_HardwareKey(b).split(' | ')[-1]:
        return No('speed is compared only on the same hardware and machine')
    if (Get_EngineKey(a), a.get('context'), Get_LoadKey(a), Get_SpeedProtocol(a)) != (
            Get_EngineKey(b), b.get('context'), Get_LoadKey(b), Get_SpeedProtocol(b)):
        return No('the speed runs used different tests, engines, contexts or load settings')
    return {'kind': 'speed', 'hardware': Get_HardwareKey(a), **context, **Compare_Speed(await Get_Rates(conn, a['id']), await Get_Rates(conn, b['id']))}


async def Get_ComparisonResults(conn, runs, host=''):
    from .dashboards import Resolve_QualityHost

    machine = await Resolve_QualityHost(conn, host) if host else None
    groups = {}
    for item in runs:
        run = item['run']
        if run['kind'] == 'quality' and run['host_id'] and (machine is None or machine['id'] == run['host_id']):
            groups.setdefault(run['host_id'], []).append(run)

    for item in runs[1:]:
        first, run = runs[0]['run'], item['run']
        if first['kind'] != 'quality' or run['kind'] != 'quality':
            item['versus_first'] = await Compare_Runs(conn, first, run)

    results = []
    for host_id, group in groups.items():
        first = group[0]
        results.append({'host': {'id': host_id, 'name': first['host_name']}, 'comparisons': [
            {'against': first['id'], 'run_id': run['id'], **await Compare_Runs(conn, first, run)}
            for run in group[1:]
        ]})
    if machine:
        return {'runs': runs, 'host': machine, 'comparisons': results[0]['comparisons'] if results else []}
    return {'runs': runs, 'hosts': results}


async def Get_Standings(conn, set_name, thinking='off', host='', hosts=''):
    from .dashboards import Group_QualityResults, Resolve_Selection
    if hosts:
        machines = await Resolve_Selection(conn, hosts)
        parts = [{'host': machine, **await Get_HostStandings(conn, machine['id'], set_name, thinking)} for machine in machines]
        return {**(parts[0] if parts else {'set': set_name, 'thinking': thinking}), 'machines': machines, 'hosts': parts,
                'method_id': parts[0]['method_id'] if len({p['method_id'] for p in parts}) == 1 else None,
                'other_versions': sum(p['other_versions'] for p in parts),
                'rows': [row for part in parts for row in part['rows']]}

    async def Calculate(host_id):
        return await Get_HostStandings(conn, host_id, set_name, thinking)

    return await Group_QualityResults(conn, host, Calculate)


async def Get_HostStandings(conn, host_id, set_name, thinking):
    """Every model's newest counted result on one set's current test version, each compared question by question with the best."""
    from .dashboards import COUNTED_QUALITY_SQL, Get_CurrentMethods, IDENTITY_COLUMNS
    from .testcatalog import MMLUPRO_FULL_TITLE, MMLUPRO_SAMPLE_TITLE, PUBLIC_SET_LABEL, PUBLIC_SETS
    metadata = {'public_set_label': PUBLIC_SET_LABEL} if set_name in PUBLIC_SETS else {}
    if set_name == 'mmlupro':
        metadata['set_title'] = MMLUPRO_SAMPLE_TITLE
    methods, other_versions = await Get_CurrentMethods(conn, host_id, [set_name], thinking, include_size=True)
    method = methods.get(set_name)
    if not method:
        return {**metadata, 'set': set_name, 'thinking': thinking, 'method_id': None, 'rows': [], 'other_versions': other_versions}
    method, size = method
    candidates = await (await conn.execute(
        f"""SELECT {IDENTITY_COLUMNS},
                  q.correct, q.total, q.percent, q.extra->'truncated' AS truncated, q.extra->'unreadable' AS unreadable,
                  q.extra->'ci95' AS ci95, q.extra->'metrics' AS metrics, r.settings->>'sample' AS sample
           FROM runs r JOIN quality_scores q ON q.run_id = r.id
           WHERE r.host_id = %s AND {COUNTED_QUALITY_SQL} AND q.set_name = %s AND r.summary->>'method_id' = %s
             AND q.total = %s AND q.percent IS NOT NULL
             AND coalesce(r.summary->>'thinking', 'off') = %s
           ORDER BY r.finished_at DESC NULLS LAST, r.id""", (host_id, set_name, method, size, thinking))).fetchall()
    setups = {}
    for row in candidates:
        setups.setdefault(Get_SetupKey(row), row)
    rows = list(setups.values())
    for row in rows:
        for field in ('hardware', 'settings', 'tags', 'concurrent_group'):
            row.pop(field)
    rows.sort(key=lambda r: -(r['percent'] or 0))
    if rows:
        if set_name == 'mmlupro' and rows[0]['sample'] == 'full':
            metadata['set_title'] = MMLUPRO_FULL_TITLE
        best = await Get_Answers(conn, rows[0]['id'])
        rows[0].update(versus_best={'verdict': 'best'}, rank=1)
        for rank, row in enumerate(rows[1:], 2):
            row.update(versus_best=Compare_Paired(best, await Get_Answers(conn, row['id'])), rank=rank)
    return {**metadata, 'set': set_name, 'thinking': thinking, 'method_id': method, 'rows': rows, 'other_versions': other_versions,
            'note': 'Each setup is compared with the best on its machine on the same questions. "Too close to call" means this number of questions cannot separate them.'}
