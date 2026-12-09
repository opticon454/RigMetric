"""Dashboard calculations. Each returns plain data, so the same numbers feed the charts, the table view, exports and MCP."""
import statistics
from collections import defaultdict
from uuid import UUID

from fastapi import HTTPException

from .queries import RAM_EXPR, VALID_QUALITY_SQL

BUCKETS = [(8, '<=8 GB'), (16, '9-16 GB'), (24, '17-24 GB'), (32, '25-32 GB'), (64, '33-64 GB'), (128, '65-128 GB')]
DEFAULT_SETS = ['tools', 'instructions', 'coding', 'reasoning', 'longcontext']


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


def Group_TradeoffRuns(runs):
    """Group fastest first. The extremes of each group must be within 5% of the lower value."""
    groups = []
    for run in sorted(runs, key=lambda r: -r['tps']):
        candidate = None
        for group in reversed(groups):
            if group['max_tps'] > run['tps'] * 1.05:
                break
            low = min(group['min_quality'], run['quality'])
            high = max(group['max_quality'], run['quality'])
            if high > low * 1.05:
                continue
            group.update(min_quality=low, max_quality=high)
            candidate = group
            break
        if candidate is None:
            groups.append({'max_tps': run['tps'], 'min_quality': run['quality'], 'max_quality': run['quality'], 'runs': [run]})
        else:
            candidate['runs'].append(run)
    return [group['runs'] for group in groups]


def Get_TradeoffPoint(runs):
    newest = max(runs, key=lambda r: r['run_order'])
    oldest = min(runs, key=lambda r: r['run_order'])
    by_setup = defaultdict(list)
    for run in runs:
        by_setup[run['gpu_mode']].append(run)
    members = []
    for gpu, setup_runs in sorted(by_setup.items()):
        member = {'host': newest['host_name'], 'gpus': gpu or 'unknown GPU',
                  'tps': statistics.median(r['tps'] for r in setup_runs), 'runs': len(setup_runs),
                  'speed_runs': [{'id': str(r['run_id']), 'tps': r['tps'], 'engine': r['engine'],
                                  'finished_at': r['finished_at'].isoformat() if r['finished_at'] else None}
                                 for r in sorted(setup_runs, key=lambda r: -r['run_order'])]}
        if setup_runs[0]['quality'] is not None:
            member['quality'] = setup_runs[0]['quality']
        members.append(member)
    vram = [r['vram_mib'] / 1024 for r in runs if r['vram_mib']]
    gb = statistics.median(vram) if vram else None
    point = {'family': newest['family_label'], 'quantisation': newest['quant_label'], 'tps': statistics.median(r['tps'] for r in runs),
             'runs': len(runs), 'machines': 1, 'setups': [{'host': m['host'], 'gpus': m['gpus']} for m in members], 'members': members,
             'memory_gb': gb, 'cloud': newest['cloud'], 'bucket': 'Cloud' if newest['cloud'] else Get_MemoryBucket(gb),
             'tags': sorted({tag for r in runs for tag in (r['tags'] or [])}), 'run_id': str(newest['run_id']), 'point_id': str(oldest['run_id'])}
    if newest['quality'] is not None:
        point.update(quality=statistics.median(m['quality'] for m in members),
                     quality_runs=min(r['quality_runs'] for r in runs), quality_sets=min(r['quality_sets'] for r in runs))
    return point


COUNTED_QUALITY_SQL = (
    "r.kind = 'quality' AND r.status = 'complete' AND NOT r.legacy AND NOT r.held "
    "AND r.summary->>'method_id' IS NOT NULL AND coalesce(r.settings->>'smoke', 'false') <> 'true' "
    f"AND {VALID_QUALITY_SQL}"
)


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


async def Get_CurrentMethods(conn, host_id, sets, thinking='off'):
    """The test version each set is ranked on, so results from different versions or thinking modes are never mixed (docs/plan-measurement-accuracy.md):
    the version with the most results in this thinking mode, the newest on a tie. Also returns how many results other versions hold."""
    rows = await (await conn.execute(
        f"""SELECT q.set_name, r.summary->>'method_id' AS method, count(*) AS n, max(r.finished_at) AS newest
           FROM runs r JOIN quality_scores q ON q.run_id = r.id
           WHERE r.host_id = ANY(%s) AND {COUNTED_QUALITY_SQL} AND q.set_name = ANY(%s)
             AND coalesce(r.summary->>'thinking', 'off') = %s
           GROUP BY 1, 2 ORDER BY 1, n DESC, newest DESC, method""", (host_id if isinstance(host_id, list) else [host_id], sets, thinking))).fetchall()
    methods, others = {}, 0
    for row in rows:
        if row['set_name'] in methods:
            others += row['n']
        else:
            methods[row['set_name']] = row['method']
    return methods, others


async def Get_MergedTradeoff(conn, machines, params):
    """Trade-off points for each chosen machine on the same test version of each set."""
    sets = [s for s in (params.get('sets') or ','.join(DEFAULT_SETS)).split(',') if s in DEFAULT_SETS]
    thinking = 'on' if params.get('thinking') == 'on' else 'off'
    methods, others = await Get_CurrentMethods(conn, [m['id'] for m in machines], sets, thinking)
    parts = [(m['name'], await Get_HostTradeoff(conn, m['id'], params, (methods, 0))) for m in machines]
    points, unscored = ([{**p, 'host': name} for name, d in parts for p in d[key]] for key in ('points', 'unscored'))
    points.sort(key=lambda p: -p['tps'])
    unscored.sort(key=lambda p: -p['tps'])
    for p in points:
        p.pop('frontier_rank', None)
    frontier = Get_Frontier(points)
    for n, p in enumerate(frontier, 1):
        p['frontier_rank'] = n
    return {'machines': machines, 'points': points, 'unscored': unscored, 'frontier': frontier, 'cards': Get_Cards(points), 'sets': sets,
            'sets_total': len(sets), 'min_sets': int(params.get('min_sets', 2)), 'thinking': thinking, 'methods': methods, 'other_versions': others,
            'shared_excluded': sum(d['shared_excluded'] for _, d in parts),
            'footnote': f"Medians over {sum(p['runs'] for p in points)} scored speed runs, grouped within each machine."}


async def Get_Tradeoff(conn, params):
    if params.get('hosts'):
        return await Get_MergedTradeoff(conn, await Resolve_Selection(conn, params['hosts']), params)

    async def Calculate(host_id):
        return await Get_HostTradeoff(conn, host_id, params)

    return await Group_QualityResults(conn, params.get('host'), Calculate)


async def Get_HostTradeoff(conn, host_id, params, current=None):
    """Quality against speed per model and quantisation, with quality matched to the recorded GPU setup."""
    sets = [s for s in (params.get('sets') or ','.join(DEFAULT_SETS)).split(',') if s in DEFAULT_SETS]
    min_sets = int(params.get('min_sets', 2))
    max_prompt = int(params.get('max_prompt_tokens', 2000))
    since = params.get('since_days')
    include_shared = str(params.get('include_shared', '')).lower() == 'true'
    solo_only = not include_shared or params.get('solo_only') == 'true' or params.get('shared_excluded') == '1'
    where_speed = ["kind = 'speed'", "status = 'complete'", 'NOT legacy AND NOT held', "(summary->'medians'->>'decode_tokens_per_second') IS NOT NULL", 'prompt_tokens <= %s', 'host_id = %s']
    if solo_only:
        where_speed.append('concurrent_models = 1')
    values = [max_prompt, host_id]
    if solo_only:
        where_speed.append('(concurrent_group IS NULL OR concurrent_group = \'\')')
    for name, column in (('gpu_mode', 'gpu_mode'), ('engine', 'engine'), ('family', 'family'), ('quantisation', 'quantisation'), ('model_family', 'model_family')):
        if params.get(name):
            where_speed.append(f'{column} = ANY(%s)')
            values.append(params[name].split(','))
    if params.get('ram'):   # RAM changes speed, not quality, so only the speed rows are narrowed (quality runs often did not record it)
        where_speed.append(f'({RAM_EXPR}) = ANY(%s)')
        values.append(params['ram'].split(','))
    if params.get('user'):   # who queued the run (jobs.created_by_id, matched on the user's name), a substring match
        where_speed.append("job_id IN (SELECT id FROM jobs WHERE created_by_id IN (SELECT id FROM users WHERE concat_ws(' ', username, display_name) ILIKE %s))")
        values.append('%' + params['user'] + '%')
    if since:
        where_speed.append('finished_at >= now() - make_interval(days => %s)')
        values.append(int(since))
    speed_rows = await (await conn.execute(
        f"""SELECT lower(family) AS family, lower(quantisation) AS quant, family AS family_label, quantisation AS quant_label,
                   coalesce(gpu_mode, '') AS gpu_mode, engine, finished_at,
                   (SELECT name FROM hosts WHERE id = runs.host_id) AS host_name,
                   (summary->'medians'->>'decode_tokens_per_second')::float AS tps, tags,
                   (SELECT sum(v::float) FROM jsonb_each_text(CASE WHEN jsonb_typeof(raw->'allocated_vram_mib') = 'object'
                                                                    THEN raw->'allocated_vram_mib' ELSE '{{}}'::jsonb END) AS e(k, v)
                    WHERE v ~ '^[0-9.]+$') AS vram_mib,
                   id AS run_id, COALESCE(gpu_mode = 'cloud', false) AS cloud
            FROM runs WHERE {' AND '.join(where_speed)} ORDER BY finished_at ASC NULLS FIRST, id""", values)).fetchall()
    shared_where = ["kind = 'speed'", "status = 'complete'", 'NOT legacy AND NOT held', "(summary->'medians'->>'decode_tokens_per_second') IS NOT NULL", 'prompt_tokens <= %s', 'host_id = %s', 'concurrent_models > 1']
    shared_values = [max_prompt, host_id]
    for name, column in (('gpu_mode', 'gpu_mode'), ('engine', 'engine'), ('family', 'family'), ('quantisation', 'quantisation'), ('model_family', 'model_family')):
        if params.get(name):
            shared_where.append(f'{column} = ANY(%s)')
            shared_values.append(params[name].split(','))
    if params.get('ram'):
        shared_where.append(f'({RAM_EXPR}) = ANY(%s)')
        shared_values.append(params['ram'].split(','))
    if params.get('user'):   # who queued the run (jobs.created_by_id, matched on the user's name), a substring match
        shared_where.append("job_id IN (SELECT id FROM jobs WHERE created_by_id IN (SELECT id FROM users WHERE concat_ws(' ', username, display_name) ILIKE %s))")
        shared_values.append('%' + params['user'] + '%')
    if since:
        shared_where.append('finished_at >= now() - make_interval(days => %s)')
        shared_values.append(int(since))
    cursor = await conn.execute(
        f"""SELECT count(*) AS count FROM runs WHERE {' AND '.join(shared_where)}""", shared_values)
    shared_excluded_speed = (await cursor.fetchone())['count']
    # One run per quality set is normal for live runs, and old result files hold several sets in one run, so scores are first averaged per set
    # across completed runs on the same GPU setup, then the sets are averaged.
    quality_where = [COUNTED_QUALITY_SQL, 'r.host_id = %s', 'q.set_name = ANY(%s)']
    quality_values = [host_id, sets]
    if solo_only:
        quality_where.append('r.concurrent_models = 1')
    for name, column in (('gpu_mode', 'r.gpu_mode'), ('engine', 'r.engine')):
        if params.get(name):
            quality_where.append(f'{column} = ANY(%s)')
            quality_values.append(params[name].split(','))
    if params.get('user'):   # who queued the run (jobs.created_by_id, matched on the user's name), a substring match
        quality_where.append("r.job_id IN (SELECT id FROM jobs WHERE created_by_id IN (SELECT id FROM users WHERE concat_ws(' ', username, display_name) ILIKE %s))")
        quality_values.append('%' + params['user'] + '%')
    if since:
        quality_where.append('r.finished_at >= now() - make_interval(days => %s)')
        quality_values.append(int(since))
    thinking = 'on' if params.get('thinking') == 'on' else 'off'
    methods, other_versions = current or await Get_CurrentMethods(conn, host_id, sets, thinking)
    quality_where.extend(("(q.set_name, r.summary->>'method_id') IN (SELECT * FROM unnest(%s::text[], %s::text[]))",
                          "coalesce(r.summary->>'thinking', 'off') = %s"))
    quality_values.extend((list(methods), list(methods.values()), thinking))
    quality_rows = await (await conn.execute(
        f"""WITH per_set AS (
               SELECT lower(r.family) AS family, lower(r.quantisation) AS quant, q.set_name, coalesce(r.gpu_mode, '') AS gpu_mode,
                      avg(q.percent) AS percent, count(*) AS runs
               FROM runs r JOIN quality_scores q ON q.run_id = r.id
               WHERE {' AND '.join(quality_where)} GROUP BY 1, 2, 3, 4)
           SELECT family, quant, gpu_mode, avg(percent) AS composite, count(*) AS n_sets, max(runs) AS runs
           FROM per_set GROUP BY 1, 2, 3 HAVING count(*) >= %s""",
        (*quality_values, min_sets))).fetchall()
    q_shared_where = [COUNTED_QUALITY_SQL, 'r.host_id = %s', 'q.set_name = ANY(%s)', 'r.concurrent_models > 1']
    q_shared_values = [host_id, sets]
    for name, column in (('gpu_mode', 'r.gpu_mode'), ('engine', 'r.engine')):
        if params.get(name):
            q_shared_where.append(f'{column} = ANY(%s)')
            q_shared_values.append(params[name].split(','))
    if params.get('user'):   # who queued the run (jobs.created_by_id, matched on the user's name), a substring match
        q_shared_where.append("r.job_id IN (SELECT id FROM jobs WHERE created_by_id IN (SELECT id FROM users WHERE concat_ws(' ', username, display_name) ILIKE %s))")
        q_shared_values.append('%' + params['user'] + '%')
    if since:
        q_shared_where.append('r.finished_at >= now() - make_interval(days => %s)')
        q_shared_values.append(int(since))
    cursor = await conn.execute(
        f"""SELECT count(DISTINCT r.id) AS count FROM runs r JOIN quality_scores q ON q.run_id = r.id
           WHERE {' AND '.join(q_shared_where)}""", q_shared_values)
    shared_excluded_quality = (await cursor.fetchone())['count']
    quality = {(r['family'], r['quant'], r['gpu_mode']): (r['composite'], r['runs'], r['n_sets']) for r in quality_rows}
    groups = defaultdict(list)
    matched = set()
    unscored = []
    for order, r in enumerate(speed_rows):
        key = (r['family'], r['quant'], r['gpu_mode'])
        score, quality_runs, quality_sets = quality.get(key, (None, None, None))
        matched.add(key)
        run = {**r, 'quality': score, 'quality_runs': quality_runs, 'quality_sets': quality_sets, 'run_order': order}
        if score is None:
            unscored.append(Get_TradeoffPoint([run]))
        else:
            groups[r['family'], r['quant'], r['cloud']].append(run)
    points = [Get_TradeoffPoint(cluster) for runs in groups.values() for cluster in Group_TradeoffRuns(runs)]
    wanted = [b for b in (params.get('bucket') or '').split(',') if b]
    if wanted:
        points = [p for p in points if p['bucket'] in wanted]
        unscored = [p for p in unscored if p['bucket'] in wanted]
    frontier = Get_Frontier(points)
    for n, p in enumerate(frontier, 1):
        p['frontier_rank'] = n
    shared_excluded = shared_excluded_speed + shared_excluded_quality if solo_only else 0
    return {'points': sorted(points, key=lambda p: -p['tps']), 'unscored': sorted(unscored, key=lambda p: -p['tps']), 'frontier': frontier,
            'cards': Get_Cards(points), 'sets': sets, 'sets_total': len(sets), 'min_sets': min_sets, 'max_prompt_tokens': max_prompt,
            'unmatched_quality_groups': len(quality.keys() - matched),
            'footnote': f"Medians over {sum(p['runs'] for p in points)} scored speed runs on this machine.",
            'shared_excluded': shared_excluded, 'thinking': thinking, 'methods': methods, 'other_versions': other_versions}
