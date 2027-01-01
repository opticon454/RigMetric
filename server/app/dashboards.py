"""Dashboard calculations. Each returns plain data, so the same numbers feed the charts, the table view, exports and MCP."""
import statistics
from collections import defaultdict
from uuid import UUID

from fastapi import HTTPException

from .queries import RAM_EXPR, VALID_QUALITY_SQL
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
            member['quality_engines'] = setup_runs[0]['quality_engines']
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


async def Read_QualityEvidence(conn, host_id, families, scope=(), scope_values=()):
    if not host_id or not families:
        return []
    return await (await conn.execute(
        f"""SELECT r.id AS run_id, lower(r.family) AS family, lower(r.quantisation) AS quant, r.quantisation,
                   r.engine, coalesce(r.gpu_mode, '') AS gpu_mode, coalesce(r.summary->>'thinking', 'off') AS thinking,
                   r.summary->>'method_id' AS method_id, q.set_name, q.total AS question_count, q.percent, r.finished_at,
                   ({' AND '.join(scope) or 'TRUE'}) AS score_eligible
            FROM runs r JOIN quality_scores q ON q.run_id = r.id
            WHERE r.host_id = %s AND lower(r.family) = ANY(%s) AND {COUNTED_QUALITY_SQL} AND q.percent IS NOT NULL
            ORDER BY r.finished_at DESC NULLS LAST, r.id, q.set_name""", (*scope_values, host_id, list(families)))).fetchall()


def Match_QualityEvidence(rows, speed, sets, methods, thinking, min_sets=2):
    groups = {reason: [] for reason in ('direct', 'other_gpu', 'other_version', 'other_thinking', 'insufficient_sets', 'other_quantisation')}
    by_gpu = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if row['quant'] != speed['quant']:
            reason = 'other_quantisation'
        elif row['set_name'] not in sets:
            reason = 'insufficient_sets'
        elif row['thinking'] != thinking:
            reason = 'other_thinking'
        elif row['method_id'] != methods.get(row['set_name']):
            reason = 'other_version'
        elif row['gpu_mode'] == speed['gpu_mode']:
            reason = 'direct'
        elif row['gpu_mode'] and speed['gpu_mode']:
            reason = 'other_gpu'
            if row['score_eligible']:
                by_gpu[row['gpu_mode']][row['set_name']].append(row)
        else:
            reason = 'insufficient_sets'
        groups[reason].append(row)

    eligible = [(gpu, per_set) for gpu, per_set in by_gpu.items() if len(per_set) >= min_sets]
    if not eligible:
        return groups, None

    def Rank_Setup(setup):
        gpu, per_set = setup
        newest = max((row['finished_at'] for matches in per_set.values() for row in matches if row['finished_at']), default=None)
        return len(per_set), newest is not None, newest, gpu

    gpu, chosen = max(eligible, key=Rank_Setup)
    sources = [row for row in groups['other_gpu'] if row['gpu_mode'] == gpu and row['score_eligible']]
    return groups, {'reason': 'other_gpu', 'sources': sources,
                    'score': statistics.mean(statistics.mean(row['percent'] for row in matches) for matches in chosen.values()),
                    'sets': len(chosen), 'runs': max(map(len, chosen.values()))}


def Get_QualitySource(row):
    return {**{key: row[key] for key in ('run_id', 'set_name', 'engine', 'gpu_mode', 'quantisation', 'thinking',
                                         'method_id', 'question_count', 'percent')},
            'finished_at': row['finished_at'].isoformat() if row['finished_at'] else None}


def Get_RelatedQuality(rows, speed, sets, methods, thinking, min_sets):
    groups, linked = Match_QualityEvidence(rows, speed, sets, methods, thinking, min_sets)
    if linked:
        return {**linked, 'sources': [Get_QualitySource(row) for row in linked['sources']]}
    insufficient = groups['direct'] + groups['other_gpu'] + groups['insufficient_sets']
    for reason, sources in (('other_version', groups['other_version']), ('other_thinking', groups['other_thinking']),
                            ('insufficient_sets', insufficient), ('other_quantisation', groups['other_quantisation'])):
        if sources:
            return {'reason': reason, 'sources': [Get_QualitySource(row) for row in sources]}
    return {'reason': 'not_tested', 'sources': []}


async def Get_RunQuality(conn, run):
    if not run['host_id'] or not run['family']:
        return []
    rows = await Read_QualityEvidence(conn, run['host_id'], [run['family'].lower()])
    quant = run['quantisation'].lower() if run['quantisation'] is not None else None
    rows = [row for row in rows if row['quant'] == quant]
    if not rows:
        return []
    sets = {row['set_name'] for row in rows}
    recorded_thinking = run['summary'].get('thinking') or run['settings'].get('thinking')
    thinking = 'on' if recorded_thinking == 'on' else 'off'
    methods, _ = await Get_CurrentMethods(conn, run['host_id'], list(sets), thinking)
    speed = {'quant': quant, 'gpu_mode': run['gpu_mode'] or ''}
    groups, linked = Match_QualityEvidence(rows, speed, sets, methods, thinking)
    chosen = {(row['run_id'], row['set_name']) for row in linked['sources']} if linked else set()
    seen, sources = set(), []
    for matches in groups.values():
        for row in sorted(matches, key=lambda row: ((row['run_id'], row['set_name']) not in chosen,
                                                    row['gpu_mode'] != speed['gpu_mode'], row['engine'] != run['engine'])):
            key = tuple(row[k] for k in ('set_name', 'engine', 'gpu_mode', 'thinking', 'method_id'))
            if key in seen:
                continue
            seen.add(key)
            differences = [label for label, differs in (
                ('engine', row['engine'] != run['engine']), ('GPU setup', row['gpu_mode'] != speed['gpu_mode']),
                ('thinking', row['thinking'] != thinking),
                ('test version', row['set_name'] in methods and row['method_id'] != methods[row['set_name']])) if differs]
            sources.append({**Get_QualitySource(row), 'differences': differences})
            if len(sources) == 12:
                return sources
    return sources


async def Get_MergedTradeoff(conn, machines, params, *, include_related=True):
    """Trade-off points for each chosen machine on the same test version of each set."""
    sets = [s for s in (params.get('sets') or ','.join(DEFAULT_SETS)).split(',') if s in DEFAULT_SETS]
    thinking = 'on' if params.get('thinking') == 'on' else 'off'
    methods, others = await Get_CurrentMethods(conn, [m['id'] for m in machines], sets, thinking)
    parts = [(m['name'], await Get_HostTradeoff(conn, m['id'], params, (methods, 0), include_related=include_related)) for m in machines]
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


async def Get_HostTradeoff(conn, host_id, params, current=None, *, include_related=True):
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
    quality_scope, scope_values = [], []
    if solo_only:
        quality_scope.append('r.concurrent_models = 1')
    if params.get('user'):
        quality_scope.append("r.job_id IN (SELECT id FROM jobs WHERE created_by_id IN (SELECT id FROM users WHERE concat_ws(' ', username, display_name) ILIKE %s))")
        scope_values.append('%' + params['user'] + '%')
    if since:
        quality_scope.append('r.finished_at >= now() - make_interval(days => %s)')
        scope_values.append(int(since))
    quality_where = [COUNTED_QUALITY_SQL, 'r.host_id = %s', 'q.set_name = ANY(%s)', *quality_scope]
    quality_values = [host_id, sets, *scope_values]
    for name, column in (('gpu_mode', 'r.gpu_mode'), ('engine', 'r.engine')):
        if params.get(name):
            quality_where.append(f'{column} = ANY(%s)')
            quality_values.append(params[name].split(','))
    thinking = 'on' if params.get('thinking') == 'on' else 'off'
    methods, other_versions = current or await Get_CurrentMethods(conn, host_id, sets, thinking)
    quality_where.extend(("(q.set_name, r.summary->>'method_id') IN (SELECT * FROM unnest(%s::text[], %s::text[]))",
                          "coalesce(r.summary->>'thinking', 'off') = %s"))
    quality_values.extend((list(methods), list(methods.values()), thinking))
    quality_rows = await (await conn.execute(
        f"""WITH per_set AS (
               SELECT lower(r.family) AS family, lower(r.quantisation) AS quant, q.set_name, coalesce(r.gpu_mode, '') AS gpu_mode,
                      avg(q.percent) AS percent, count(*) AS runs, array_agg(DISTINCT r.engine ORDER BY r.engine) AS engines
               FROM runs r JOIN quality_scores q ON q.run_id = r.id
               WHERE {' AND '.join(quality_where)} GROUP BY 1, 2, 3, 4)
           SELECT family, quant, gpu_mode, avg(percent) AS composite, count(*) AS n_sets, max(runs) AS runs, json_agg(engines) AS engines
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
    quality = {(r['family'], r['quant'], r['gpu_mode']): r for r in quality_rows}
    groups, unscored_groups = defaultdict(list), defaultdict(list)
    matched = set()
    for order, r in enumerate(speed_rows):
        key = (r['family'], r['quant'], r['gpu_mode'])
        matched.add(key)
        run = {**r, 'quality': None, 'run_order': order}
        if direct := quality.get(key):
            run.update(quality=direct['composite'], quality_runs=direct['runs'], quality_sets=direct['n_sets'],
                       quality_engines=sorted({engine for engines in direct['engines'] for engine in engines}, key=lambda engine: (engine is None, engine)))
            groups[r['family'], r['quant'], r['cloud']].append(run)
        else:
            group_key = (*key, r['engine']) if include_related else r['run_id']
            unscored_groups[group_key].append(run)
    points = [Get_TradeoffPoint(cluster) for runs in groups.values() for cluster in Group_TradeoffRuns(runs)]
    wanted = [b for b in (params.get('bucket') or '').split(',') if b]
    if wanted:
        points = [p for p in points if p['bucket'] in wanted]

    unscored = []
    evidence = defaultdict(list)
    if include_related:
        families = {runs[0]['family'] for runs in unscored_groups.values() if runs[0]['family']}
        for row in await Read_QualityEvidence(conn, host_id, families, quality_scope, scope_values):
            evidence[row['family']].append(row)
    matches = {}
    for runs in unscored_groups.values():
        point = Get_TradeoffPoint(runs)
        if wanted and point['bucket'] not in wanted:
            continue
        if include_related:
            speed = runs[0]
            key = (speed['family'], speed['quant'], speed['gpu_mode'])
            if key not in matches:
                matches[key] = Get_RelatedQuality(evidence[speed['family']], speed, sets, methods, thinking, min_sets)
            point['related_quality'] = matches[key]
        unscored.append(point)
    frontier = Get_Frontier(points)
    for n, p in enumerate(frontier, 1):
        p['frontier_rank'] = n
    shared_excluded = shared_excluded_speed + shared_excluded_quality if solo_only else 0
    return {'points': sorted(points, key=lambda p: -p['tps']), 'unscored': sorted(unscored, key=lambda p: -p['tps']), 'frontier': frontier,
            'cards': Get_Cards(points), 'sets': sets, 'sets_total': len(sets), 'min_sets': min_sets, 'max_prompt_tokens': max_prompt,
            'unmatched_quality_groups': len(quality.keys() - matched),
            'footnote': f"Medians over {sum(p['runs'] for p in points)} scored speed runs on this machine.",
            'shared_excluded': shared_excluded, 'thinking': thinking, 'methods': methods, 'other_versions': other_versions}
