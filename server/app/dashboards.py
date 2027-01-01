"""Dashboard calculations. Each returns plain data, so the same numbers feed the charts, the table view, exports and MCP."""
import statistics
from collections import defaultdict
from uuid import UUID

from fastapi import HTTPException

from .queries import RAM_EXPR, SUCCESSFUL_SPEED_SQL, USER_FILTER_SQL, VALID_QUALITY_SQL
from .Get_RunIdentity import (Get_EngineKey, Get_GpuKey, Get_LoadKey, Get_MachineKey, Get_SetupKey, Get_Speculation,
                             Get_TypicalRun, Group_SpeedRuns, Is_ShortSpeed, Normalise_Label, Normalise_Quantisation)
from .testcatalog import QUALITY_SETS

BUCKETS = [(8, '<=8 GB'), (16, '9-16 GB'), (24, '17-24 GB'), (32, '25-32 GB'), (64, '33-64 GB'), (128, '65-128 GB')]
DEFAULT_SETS = QUALITY_SETS


def Get_MemoryBucket(gb):
    if gb is None:
        return 'unknown'
    for limit, label in BUCKETS:
        if gb <= limit:
            return label
    return '>128 GB'


def Get_Frontier(points):
    """Points no other point beats on both speed and quality, fastest first. Ties on speed keep the higher quality."""
    best, frontier = None, []
    for p in sorted(points, key=lambda p: (-p['tps'], -p['quality'])):
        if best is None or p['quality'] > best:
            frontier.append(p)
            best = p['quality']
    return frontier


def Get_Cards(points, speed_floors=(20, 50), quality_floors=(80,)):
    cards = []
    for floor in speed_floors:
        pool = [p for p in points if p['tps'] >= floor]
        if pool:
            top = max(pool, key=lambda p: (p['quality'], p['tps']))
            cards.append({'title': f'Best quality at {floor} tokens/s or more', 'point': top})
    for floor in quality_floors:
        pool = [p for p in points if p['quality'] >= floor]
        if pool:
            cards.append({'title': f'Fastest with quality {floor} or more', 'point': max(pool, key=lambda p: p['tps'])})
    return cards


def Get_TradeoffPoint(runs):
    typical = Get_TypicalRun(runs)
    speed = statistics.median(r['tps'] for r in runs)
    gpu = typical['gpu_mode'] or 'Unknown GPU'
    vram = [r['vram_mib'] / 1024 for r in runs if r['vram_mib']]
    gb = statistics.median(vram) if vram else None
    member = {'host': typical['host_name'], 'gpus': gpu, 'tps': speed, 'runs': len(runs),
              'speed_runs': [{'id': str(r['id']), 'tps': r['tps'], 'engine': r['engine'],
                              'finished_at': r['finished_at'].isoformat() if r['finished_at'] else None}
                             for r in reversed(runs)]}
    cloud = gpu.casefold() == 'cloud'
    return {'family': typical['family'], 'quantisation': typical['quantisation'], 'tps': speed,
            'runs': len(runs), 'machines': 1, 'setups': [{'host': member['host'], 'gpus': gpu}], 'members': [member],
            'memory_gb': gb, 'cloud': cloud, 'bucket': 'Cloud' if cloud else Get_MemoryBucket(gb),
            'tags': sorted({tag for r in runs for tag in (r['tags'] or [])}),
            'run_id': str(typical['id']), 'point_id': str(runs[0]['id']),
            'engine': typical['engine'], 'engine_version': typical['engine_version'], 'context': typical['context'],
            'speculation': Get_Speculation(typical), 'test': (typical['settings'] or {}).get('test')}


COUNTED_QUALITY_SQL = (
    "r.kind = 'quality' AND r.status = 'complete' AND NOT r.legacy AND NOT r.held "
    "AND r.exclusion_reason IS NULL AND coalesce(r.summary#>>'{validity,status}', 'complete') = 'complete' "
    "AND r.summary->>'method_id' IS NOT NULL AND coalesce(r.settings->>'smoke', 'false') <> 'true' "
    f"AND {VALID_QUALITY_SQL}"
)
IDENTITY_COLUMNS = """r.id, r.host_id, r.host_name, r.family, r.quantisation, r.engine, r.engine_version,
    r.gpu_mode, r.context, r.concurrent_models, r.concurrent_group, r.settings, r.tags, r.finished_at,
    jsonb_build_object('gpus', r.hardware->'gpus') AS hardware"""


async def Get_QualityHosts(conn):
    return await (await conn.execute(
        f"""SELECT h.id, h.name, count(r.id) AS quality_results
            FROM hosts h LEFT JOIN runs r ON r.host_id = h.id AND {COUNTED_QUALITY_SQL}
              AND EXISTS (SELECT 1 FROM quality_scores q WHERE q.run_id = r.id)
            GROUP BY h.id ORDER BY quality_results DESC, h.name, h.id""")).fetchall()


async def Resolve_QualityHost(conn, host):
    try:
        host_id = UUID(host)
    except ValueError:
        host_id = None
    row = await (await conn.execute(
        'SELECT id, name FROM hosts WHERE id = %s OR name = %s ORDER BY (id = %s) DESC NULLS LAST LIMIT 1',
        (host_id, host, host_id))).fetchone()
    if row is None:
        raise HTTPException(404, 'host not found')
    return row


async def Resolve_Selection(conn, hosts):
    """The machines of a `hosts` choice: 'all', or names or IDs separated by commas."""
    if hosts == 'all':
        return [{'id': m['id'], 'name': m['name']} for m in await Get_QualityHosts(conn)]
    return [await Resolve_QualityHost(conn, h) for h in hosts.split(',') if h]


async def Group_QualityResults(conn, host, calculate):
    if host:
        machine = await Resolve_QualityHost(conn, host)
        return {'host': machine, **await calculate(machine['id'])}
    return {'hosts': [{'host': {'id': machine['id'], 'name': machine['name']}, **await calculate(machine['id'])}
                      for machine in await Get_QualityHosts(conn)]}


async def Get_CurrentMethods(conn, host_id, sets, thinking='off', *, include_size=False):
    rows = await (await conn.execute(
        f"""SELECT q.set_name, r.summary->>'method_id' AS method, q.total, count(*) AS n, max(r.finished_at) AS newest
            FROM runs r JOIN quality_scores q ON q.run_id = r.id
            WHERE r.host_id = %s AND {COUNTED_QUALITY_SQL} AND q.set_name = ANY(%s)
              AND coalesce(r.summary->>'thinking', 'off') = %s AND q.percent IS NOT NULL
            GROUP BY 1, 2, 3 ORDER BY 1, n DESC, newest DESC, method, q.total DESC""",
        (host_id, sets, thinking))).fetchall()
    methods, others = {}, 0
    for row in rows:
        if row['set_name'] in methods:
            others += row['n']
        else:
            methods[row['set_name']] = (row['method'], row['total'])
    return (methods if include_size else {name: method for name, (method, _) in methods.items()}), others


async def Read_QualityEvidence(conn, host_id, families, scope=(), scope_values=()):
    if not host_id or not families:
        return []
    return await (await conn.execute(
        f"""SELECT {IDENTITY_COLUMNS}, r.id AS run_id, r.exclusion_reason, r.status,
                   coalesce(r.summary->>'thinking', 'off') AS thinking, r.summary->>'method_id' AS method_id,
                   q.set_name, q.total AS question_count,
                   CASE WHEN r.status = 'complete' AND coalesce(r.summary#>>'{{validity,status}}', 'complete') = 'complete' THEN q.percent END AS percent,
                   ({COUNTED_QUALITY_SQL} AND ({' AND '.join(scope) or 'TRUE'})) AS score_eligible
            FROM runs r JOIN quality_scores q ON q.run_id = r.id
            WHERE r.host_id = %s AND lower(regexp_replace(btrim(r.family), '[[:space:]]+', ' ', 'g')) = ANY(%s)
              AND q.percent IS NOT NULL
            ORDER BY r.finished_at DESC NULLS LAST, r.id, q.set_name""", (*scope_values, host_id, list(families)))).fetchall()


def Get_QualitySource(row):
    return {**{key: row[key] for key in ('run_id', 'set_name', 'engine', 'engine_version', 'gpu_mode', 'context',
                                         'quantisation', 'thinking', 'method_id', 'question_count', 'percent')},
            'finished_at': row['finished_at'].isoformat() if row['finished_at'] else None}


def Get_SetupDifferences(row, speed):
    return [label for label, differs in (
        ('GPU setup', Get_GpuKey(row) != Get_GpuKey(speed)),
        ('engine', Get_EngineKey(row)[0] != Get_EngineKey(speed)[0]),
        ('engine build', Get_EngineKey(row)[1] != Get_EngineKey(speed)[1]),
        ('context', row['context'] != speed['context']),
        ('shared load', Get_LoadKey(row) != Get_LoadKey(speed)),
    ) if differs]


def Get_QualityMatches(rows, speed, sets, methods, thinking, min_sets):
    groups = defaultdict(list)
    speed_key = Get_SetupKey(speed)
    reasons = defaultdict(list)
    for row in rows:
        if Get_SetupKey(row)[3] != speed_key[3]:
            reasons['other_quantisation'].append(row)
        elif row['percent'] is None:
            reasons['invalid'].append(row)
        elif not row['score_eligible']:
            reasons['excluded' if row['exclusion_reason'] else 'ineligible'].append(row)
        elif row['thinking'] != thinking:
            reasons['other_thinking'].append(row)
        elif row['set_name'] not in sets:
            reasons['other_test'].append(row)
        else:
            groups[Get_SetupKey(row)].append(row)

    def Is_Current(row):
        return (row['method_id'], row['question_count']) == methods.get(row['set_name'])

    def Get_Choices(candidates):
        # The shared test version comes first: a few longer finalist runs must not leave every other setup unranked.
        per_set = {}
        for row in candidates:
            name, rank = row['set_name'], (Is_Current(row), row['question_count'] == 500)
            if name not in per_set or rank > per_set[name][0]:
                per_set[name] = rank, row
        return [row for _, row in per_set.values()]

    def Get_Relation(key):
        return 0 if key == speed_key else 1 if key[1] == speed_key[1] else 2

    if groups:
        choices = [(key, Get_Choices(candidates)) for key, candidates in groups.items()]
        key, sources = min(choices, key=lambda item: (
            Get_Relation(item[0]), -len(item[1]), -sum(map(Is_Current, item[1])),
            -sum(r['question_count'] == 500 for r in item[1]),
        ))
        relation = Get_Relation(key)
        rankable = relation == 0 and len(sources) >= min_sets and all(map(Is_Current, sources))
        reason = ('direct' if rankable else 'other_version' if len(sources) >= min_sets else 'insufficient_sets') if relation == 0 else (
            'other_setup' if relation == 1 else 'other_gpu')
        differences = Get_SetupDifferences(sources[0], speed)
        result = {'reason': reason, 'sources': [Get_QualitySource(row) for row in sources], 'differences': differences,
                  'sets': len(sources), 'runs': len({row['run_id'] for row in sources})}
        if len(sources) >= min_sets:
            result['score'] = statistics.mean(row['percent'] for row in sources)
        elif len(sources) == 1:
            result['score'] = sources[0]['percent']
        return result
    for reason in ('other_thinking', 'excluded', 'ineligible', 'other_test', 'other_quantisation', 'invalid'):
        if reasons[reason]:
            return {'reason': reason, 'sources': [Get_QualitySource(row) for row in Get_Choices(reasons[reason])]}
    return {'reason': 'not_tested', 'sources': []}


async def Get_RunQuality(conn, run):
    if not run['host_id'] or not run['family']:
        return [], 'unidentified_setup'
    rows = await Read_QualityEvidence(conn, run['host_id'], [Normalise_Label(run['family'])])
    thinking = (run['summary'] or {}).get('thinking') or (run['settings'] or {}).get('thinking') or 'off'
    methods, _ = await Get_CurrentMethods(conn, run['host_id'], list({row['set_name'] for row in rows}), thinking, include_size=True)
    seen, sources = set(), []
    for row in sorted(rows, key=lambda r: (bool(Get_SetupDifferences(r, run)), r['thinking'] != thinking,
                                          r['question_count'] != 500)):
        if Get_SetupKey(row)[3] != Get_SetupKey(run)[3] or row['percent'] is None:
            continue
        version = row['method_id'], row['question_count']
        key = Get_SetupKey(row), row['set_name'], row['thinking'], version
        if key in seen:
            continue
        seen.add(key)
        differences = Get_SetupDifferences(row, run)
        if row['thinking'] != thinking:
            differences.append('thinking mode')
        if methods.get(row['set_name']) != version:
            differences.append('test version')
        if not row['score_eligible']:
            differences.append('excluded from comparisons' if row['exclusion_reason'] else 'outside comparison rules')
        sources.append({**Get_QualitySource(row), 'differences': differences})
    if sources:
        return sources, None
    reason = Get_QualityMatches(rows, run, DEFAULT_SETS, methods, thinking, 2)['reason']
    return [], reason


async def Get_MergedTradeoff(conn, machines, params, *, include_related=True):
    parts = [(m['name'], await Get_HostTradeoff(conn, m['id'], params, include_related=include_related)) for m in machines]
    points, unscored, frontier = ([{**p, 'host': name} for name, d in parts for p in d[key]]
                                  for key in ('points', 'unscored', 'frontier'))
    cards = [{**c, 'point': {**c['point'], 'host': name}} for name, d in parts for c in d['cards']]
    return {**(parts[0][1] if parts else {}), 'machines': machines, 'points': points, 'unscored': unscored,
            'frontier': frontier, 'cards': cards, 'methods': parts[0][1]['methods'] if len(parts) == 1 else {},
            'other_versions': sum(d['other_versions'] for _, d in parts),
            'shared_excluded': sum(d['shared_excluded'] for _, d in parts),
            'footnote': 'Speed and quality are ranked on each machine separately.'}


async def Get_Tradeoff(conn, params):
    if params.get('hosts'):
        return await Get_MergedTradeoff(conn, await Resolve_Selection(conn, params['hosts']), params)

    async def Calculate(host_id):
        return await Get_HostTradeoff(conn, host_id, params)

    return await Group_QualityResults(conn, params.get('host'), Calculate)


async def Read_SpeedRuns(conn, params, host_id=None, max_prompt=None):
    where = ["r.kind = 'speed'", "r.status = 'complete'", 'NOT r.legacy AND NOT r.held',
             'r.exclusion_reason IS NULL', "coalesce(r.summary#>>'{validity,status}', 'complete') = 'complete'"]
    values = []
    if host_id is not None:
        where.append('r.host_id = %s')
        values.append(host_id)
    if max_prompt is not None:
        where.append('r.prompt_tokens <= %s')
        values.append(max_prompt)
    for name in ('engine', 'family', 'quantisation', 'gpu_mode', 'model_family'):
        if params.get(name):
            choices = params[name].split(',')
            if name == 'gpu_mode':
                continue
            if name == 'model_family':
                where.append('(r.model_family = ANY(%s) OR r.model_series = ANY(%s))')
                values.extend((choices, choices))
            elif name == 'quantisation':
                continue
            else:
                where.append(f'lower(r.{name}) = ANY(%s)')
                values.append([Normalise_Label(v) for v in choices])
    if params.get('ram'):
        where.append(f'({RAM_EXPR}) = ANY(%s)')
        values.append(params['ram'].split(','))
    if params.get('user'):
        where.append('r.' + USER_FILTER_SQL)
        values.append('%' + params['user'] + '%')
    if params.get('since_days'):
        where.append('r.finished_at >= now() - make_interval(days => %s)')
        values.append(int(params['since_days']))
    rows = await (await conn.execute(
        f"""SELECT {IDENTITY_COLUMNS}, r.prompt_tokens, {SUCCESSFUL_SPEED_SQL} AS successful_samples,
                   (r.summary->'medians'->>'decode_tokens_per_second')::float AS tps,
                   (r.summary->'medians'->>'prefill_tokens_per_second')::float AS prefill_tps,
                   (r.summary->'medians'->>'request_seconds')::float AS request_seconds,
                   (SELECT sum(v::float) FROM jsonb_each_text(CASE WHEN jsonb_typeof(r.raw->'allocated_vram_mib') = 'object'
                       THEN r.raw->'allocated_vram_mib' ELSE '{{}}'::jsonb END) AS e(k, v) WHERE v ~ '^[0-9.]+$') AS vram_mib
            FROM runs r WHERE {' AND '.join(where)} ORDER BY finished_at ASC NULLS FIRST, id""", values)).fetchall()
    if params.get('quantisation'):
        rows = [r for r in rows if Normalise_Quantisation(r['quantisation'], r['family']) in
                {Normalise_Quantisation(q, r['family']) for q in params['quantisation'].split(',')}]
    if params.get('gpu_mode'):
        options = params['gpu_mode'].split(',')
        wanted = {(Get_MachineKey(r), Get_GpuKey(r)) for r in rows if r['gpu_mode'] in options}
        rows = [r for r in rows if (Get_MachineKey(r), Get_GpuKey(r)) in wanted]
    gpu_key = params.get('gpu_key')
    if isinstance(gpu_key, tuple):
        rows = [r for r in rows if (Get_MachineKey(r), Get_GpuKey(r)) == gpu_key]
    return rows


def Is_Shared(run):
    return Get_LoadKey(run) != (1, '')


def Get_RankingPoints(points):
    """Setups scored on the same tests. Extra tests are left out of the score, so a more thoroughly tested setup stays in the ranking."""
    eligible = [p for p in points if p.get('rankable', True)]
    if not eligible:
        return []

    def Get_Covered(basket):
        return [p for p in eligible if basket <= p.get('quality_scores', {}).keys()]

    baskets = {frozenset(p.get('quality_scores', ())) for p in eligible}
    basket = max(baskets, key=lambda sets: (len(Get_Covered(sets)) * len(sets), len(sets), sorted(sets)))
    ranked = Get_Covered(basket)
    if basket:
        for point in ranked:
            point.update(quality=statistics.mean(point['quality_scores'][name] for name in basket), quality_sets=len(basket))
            point['members'][0]['quality'] = point['quality']
    return ranked


async def Get_HostTradeoff(conn, host_id, params, *, include_related=True):
    sets = [s for s in (params.get('sets') or ','.join(DEFAULT_SETS)).split(',') if s in DEFAULT_SETS]
    min_sets = int(params.get('min_sets', 2))
    max_prompt = int(params.get('max_prompt_tokens', 2000))
    thinking = 'on' if params.get('thinking') == 'on' else 'off'
    solo = str(params.get('include_shared', '')).lower() != 'true' or params.get('solo_only') == 'true' or params.get('shared_excluded') == '1'
    rows = [r for r in await Read_SpeedRuns(conn, params, host_id, max_prompt) if Is_ShortSpeed(r)]
    groups = Group_SpeedRuns(r for r in rows if not solo or not Is_Shared(r))
    verified = {(key, protocol[:-1]) for key, protocol in groups if protocol[-1] == 'off'}
    scope, values = [], []
    if solo:
        scope.append("r.concurrent_models = 1 AND coalesce(r.concurrent_group, '') = ''")
    if params.get('user'):
        scope.append('r.' + USER_FILTER_SQL)
        values.append('%' + params['user'] + '%')
    if params.get('since_days'):
        scope.append('r.finished_at >= now() - make_interval(days => %s)')
        values.append(int(params['since_days']))
    evidence = defaultdict(list)
    families = {key[2] for key, _ in groups if key[2]}
    for r in await Read_QualityEvidence(conn, host_id, families, scope, values):
        evidence[Normalise_Label(r['family'])].append(r)
    methods, other_versions = await Get_CurrentMethods(conn, host_id, sets, thinking, include_size=True)
    points, unscored = [], []
    wanted = (params.get('bucket') or '').split(',')
    for (key, protocol), runs in groups.items():
        point = Get_TradeoffPoint(runs)
        if wanted != [''] and point['bucket'] not in wanted:
            continue
        point['rankable'] = protocol[-1] == 'off' or (protocol[-1] is None and (key, protocol[:-1]) not in verified)
        matched = Get_QualityMatches(evidence[key[2]], runs[0], sets, methods, thinking, min_sets)
        if matched['reason'] == 'direct':
            point.update(quality=matched['score'], quality_runs=matched['runs'], quality_sets=matched['sets'],
                         quality_scores={r['set_name']: r['percent'] for r in matched['sources']})
            point['members'][0].update(quality=matched['score'], quality_engines=[runs[0]['engine']])
            points.append(point)
        else:
            unscored.append(point)
        if include_related:
            point['related_quality'] = matched
    ranked = Get_RankingPoints(points)
    frontier = Get_Frontier(ranked)
    for n, point in enumerate(frontier, 1):
        point['frontier_rank'] = n
    shared_excluded = sum(Is_Shared(r) for r in rows) if solo else 0
    return {'points': sorted(points, key=lambda p: -p['tps']), 'unscored': sorted(unscored, key=lambda p: -p['tps']),
            'frontier': frontier, 'cards': Get_Cards(ranked), 'sets': sets, 'sets_total': len(sets),
            'min_sets': min_sets, 'max_prompt_tokens': max_prompt, 'unmatched_quality_groups': 0,
            'footnote': 'Speed uses the median for each setup. Cards use matching tests on this machine.',
            'shared_excluded': shared_excluded, 'thinking': thinking,
            'methods': {name: method for name, (method, _) in methods.items()}, 'other_versions': other_versions}
