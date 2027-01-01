"""Shared run filters, so the table, exports, dashboards and MCP tools all mean the same thing by 'filtered'."""
import json
import zoneinfo

from fastapi import HTTPException

from .telemetry import THROTTLED_RUN

# The RAM the host had when the run was made, as one label such as "128 GB @ 3600 MT/s". Size is the installed size the kernel's total fits under
# (it reports a little less than is fitted); speed is the configured speed of the first DIMM. Either part is left out when the run did not record it.
RAM_SIZES = '4,8,12,16,24,32,48,64,96,128,192,256,384,512,768,1024,1536,2048'
RAM_EXPR = f"""NULLIF(concat_ws(' @ ',
    (SELECT min(s) || ' GB' FROM unnest(ARRAY[{RAM_SIZES}]) s WHERE (hardware->>'memory_total_kib') ~ '^[0-9]+$' AND s * 1048576::bigint >= (hardware->>'memory_total_kib')::bigint),
    COALESCE(hardware#>>'{{dimms,0,configured_speed}}', hardware#>>'{{configured_memory_speeds,0}}')), '')"""

# Cut-off and unreadable replies are marked wrong. Request failures can still invalidate a set.
VALID_QUALITY_SQL = """CASE WHEN jsonb_typeof(r.summary->'total') = 'number'
    AND jsonb_typeof(r.summary->'errors') = 'number' THEN
    (r.summary->>'errors')::float <= (r.summary->>'total')::float * 0.02 ELSE TRUE END"""
COUNTED_RUN_SQL = "status = 'complete' AND NOT legacy AND NOT held AND exclusion_reason IS NULL"
USER_FILTER_SQL = """job_id IN (SELECT j.id FROM jobs j LEFT JOIN users u ON u.id = j.created_by_id
    WHERE concat_ws(' ', u.username, u.display_name, CASE WHEN u.id IS NULL THEN j.created_by END) ILIKE %s)"""
SUCCESSFUL_SPEED_SQL = """(SELECT count(*) FROM samples s WHERE s.run_id = r.id
    AND s.phase = 'measured' AND s.ok AND s.decode_tps > 0)"""
SCORE_COLUMNS = 'set_name, correct, total, percent, extra'
SCORES_SQL = f"""SELECT {SCORE_COLUMNS}, extra->'truncated' AS truncated, extra->'unreadable' AS unreadable FROM quality_scores WHERE run_id = %s ORDER BY set_name"""


def Has_Result(run):
    return run['status'] == 'complete' and ((run.get('summary') or {}).get('validity') or {}).get('status', 'complete') == 'complete'


def Hide_UnfinishedMetrics(run):
    if not Has_Result(run):
        summary = run.get('summary') or {}
        for field in ('medians', 'stats', 'correct', 'percent', 'score', 'output_token_throughput', 'request_throughput', 'metrics', 'ci95'):
            summary.pop(field, None)


def Set_ResultFields(run, scores, sample_counts):
    summary = run.get('summary') or {}
    settings = run.get('settings') or {}
    run.update(size=settings.get('size') or summary.get('requested_total') or summary.get('total') or settings.get('runs'),
               method_id=summary.get('method_id'), thinking=summary.get('thinking') or settings.get('thinking'),
               sample_count=sample_counts['sample_count'], successful_samples=sample_counts['successful_samples'])
    if not Has_Result(run):
        Hide_UnfinishedMetrics(run)
        scores = [{**score, 'percent': None, 'extra': {
            key: value for key, value in (score['extra'] or {}).items()
            if key not in ('ci95', 'metrics', 'percent', 'score')
        }} for score in scores] if run['status'] == 'interrupted' else []
    run['score'] = scores[0]['percent'] if len(scores) == 1 else None
    return scores


FILTERS = ['kind', 'engine', 'family', 'quantisation', 'gpu_mode', 'host', 'status', 'source', 'model_family', 'shared']


def _Validate_Int_Params(params):
    for key in ('context_min', 'context_max', 'prompt_min', 'prompt_max', 'since_days'):
        if key in params and params[key]:
            try:
                int(params[key])
            except (ValueError, TypeError):
                raise HTTPException(400, f'invalid value for {key}')


def Build_RunFilter(params):
    """params is a dict of strings. Returns (WHERE sql, values). Only known columns are used; values are always bound, never interpolated."""
    _Validate_Int_Params(params)
    where, values = ['TRUE'], []
    for name in FILTERS:
        raw = params.get(name)
        if raw:
            if name == 'model_family':
                where.append('(model_family = ANY(%s) OR model_series = ANY(%s))')
                vals = [v for v in raw.split(',') if v]
                values.append(vals)
                values.append(vals)
            elif name not in ('shared',):
                column = 'host_name' if name == 'host' else name
                where.append(f'{column} = ANY(%s)')
                values.append([v for v in raw.split(',') if v])
    if params.get('legacy') in ('true', 'false'):   # results archived when the generated tests replaced the public sets
        where.append('legacy = %s')
        values.append(params['legacy'] == 'true')
    if params.get('ram'):
        where.append(f'({RAM_EXPR}) = ANY(%s)')
        values.append([v for v in params['ram'].split(',') if v])
    if params.get('user'):   # who queued the run (jobs.created_by_id, matched on the user's name), a substring match; runs without a job never match
        where.append(USER_FILTER_SQL)
        values.append(f"%{params['user']}%")
    if params.get('excluded') in ('true', 'false'):
        where.append('exclusion_reason IS ' + ('NOT NULL' if params['excluded'] == 'true' else 'NULL'))
    if params.get('tag'):
        where.append('tags && %s')
        values.append([v for v in params['tag'].split(',') if v])
    if params.get('q'):
        where.append('(family ILIKE %s OR model ILIKE %s OR quantisation ILIKE %s)')
        values += [f"%{params['q']}%"] * 3
    if params.get('since_days'):
        where.append('finished_at >= now() - make_interval(days => %s)')
        values.append(int(params['since_days']))
    if params.get('context_min'):
        where.append('context >= %s')
        values.append(int(params['context_min']))
    if params.get('context_max'):
        where.append('context <= %s')
        values.append(int(params['context_max']))
    if params.get('shared'):
        if params['shared'] == 'solo':
            where.append('concurrent_models = 1')
        elif params['shared'] == 'shared':
            where.append('concurrent_models > 1')
    if params.get('prompt_min'):
        where.append('prompt_tokens >= %s')
        values.append(int(params['prompt_min']))
    if params.get('prompt_max'):
        where.append('prompt_tokens <= %s')
        values.append(int(params['prompt_max']))
    if params.get('shared'):
        if params['shared'] == 'shared':
            where.append('concurrent_group IS NOT NULL AND concurrent_group != \'\'')
        elif params['shared'] == 'solo':
            where.append('(concurrent_group IS NULL OR concurrent_group = \'\')')
    return ' AND '.join(where), values


SORTS = {'finished_at', 'started_at', 'family', 'quantisation', 'engine', 'context', 'prompt_tokens', 'status', 'kind', 'host_name', 'model_family', 'model_series', 'concurrent_models', 'concurrent_group', 'test'}
# The test a run performed: the id the agent records in settings, else worked out from older runs' settings (speed runs show the prompt size)
TEST_EXPR = ("coalesce(settings->>'test', CASE kind WHEN 'quality' THEN 'quality.' || coalesce(settings->>'set', '?') WHEN 'load' THEN 'load.' || coalesce(settings->>'mode', '?') "
             "WHEN 'agent' THEN CASE WHEN settings->>'harness' = 'cli' THEN 'agent.cli ' || coalesce(settings->>'cli', '') || ' ' || coalesce(settings->>'task', '') ELSE 'agent.terminalbench' END "
             "WHEN 'speed' THEN 'speed, ' || coalesce(settings->>'prompt_tokens_target', 'short') || ' token prompt' ELSE kind END)")
LIST_COLUMNS = ('id, kind, status, source, host_name, engine, engine_version, family, model, quantisation, gpu_mode, context, prompt_tokens, '
                'tags, started_at, finished_at, summary, job_id, model_family, model_series, concurrent_models, concurrent_group, legacy, held, exclusion_reason, note, ' + TEST_EXPR + ' AS test')


async def Get_Runs(conn, params, limit=100, offset=0):
    where, values = Build_RunFilter(params)
    sort = params.get('sort', 'finished_at')
    sort = sort if sort in SORTS else 'finished_at'
    direction = 'ASC' if params.get('dir') == 'asc' else 'DESC'
    total = (await (await conn.execute(f'SELECT count(*) AS n FROM runs WHERE {where}', values)).fetchone())['n']
    rows = await (await conn.execute(
        f"""SELECT r.*, {THROTTLED_RUN} AS throttled, sc.*,
                (SELECT jsonb_agg(to_jsonb(q) - 'run_id' ORDER BY q.set_name) FROM quality_scores q WHERE q.run_id = r.id) AS quality
            FROM (SELECT {LIST_COLUMNS}, settings, jsonb_build_object('gpus', hardware->'gpus') AS hardware
                  FROM runs WHERE {where}
                  ORDER BY {sort} {direction} NULLS LAST, id LIMIT %s OFFSET %s) r
            CROSS JOIN LATERAL (
                SELECT count(*) AS sample_count, count(*) FILTER (WHERE ok) AS successful_samples
                FROM samples s WHERE s.run_id = r.id AND s.phase = 'measured'
            ) sc
            ORDER BY {sort} {direction} NULLS LAST, id""",
        values + [min(limit, 5000), offset])).fetchall()
    for row in rows:
        row['quality'] = Set_ResultFields(row, row['quality'] or [], row)
        row.pop('settings')
        row.pop('hardware')
    return total, rows


DROPDOWNS = ('kind', 'engine', 'family', 'quantisation', 'gpu_mode', 'host', 'status', 'tag', 'model_family', 'ram')


async def Get_FilterOptions(conn, params=None):
    """Distinct values for the filter controls. With params (the filters already chosen) each list shows only what exists alongside the other
    choices, so picking a model lists only that model's quantisations. A list ignores its own choice, so it never shrinks to the one picked."""
    chosen = {k: v for k, v in (params or {}).items() if k in DROPDOWNS and v}
    out = {}
    for key in DROPDOWNS:
        where, values = Build_RunFilter({k: v for k, v in chosen.items() if k != key})
        if key == 'tag':
            sql = f'SELECT DISTINCT unnest(tags) AS v FROM runs WHERE {where} ORDER BY v'
        elif key == 'model_family':
            sql = f'SELECT v FROM (SELECT model_family AS v FROM runs WHERE {where} UNION SELECT model_series AS v FROM runs WHERE {where}) x WHERE v IS NOT NULL ORDER BY v'
            values = values + values
        elif key == 'ram':
            sql = f'SELECT v FROM (SELECT {RAM_EXPR} AS v FROM runs WHERE {where}) x WHERE v IS NOT NULL GROUP BY v ORDER BY v'
        else:
            column = 'host_name' if key == 'host' else key
            sql = f'SELECT {column} AS v FROM runs WHERE {where} AND {column} IS NOT NULL GROUP BY {column} ORDER BY {column}'
        out[key] = [r['v'] for r in await (await conn.execute(sql, values)).fetchall()]
    return out


async def Get_JobPage(conn, params, limit, offset):
    """Page the whole job list after filtering and sorting, with filter choices from every job."""
    try:
        filters = json.loads(params.get('filters', '{}'))
        tz = params.get('tz', 'UTC')
        zoneinfo.ZoneInfo(tz)
    except (ValueError, TypeError, zoneinfo.ZoneInfoNotFoundError):
        raise HTTPException(400, 'invalid job filters or time zone')
    fields = {'queued': "to_char(queued_at AT TIME ZONE %s, 'FMDD Mon YYYY, FMHH12:MI am')", 'by': 'user_name',
              'host': 'host', 'plan': "COALESCE(plan, trigger)", 'engine': "COALESCE(engines, '')",
              'model': "COALESCE(models, '')", 'gpus': "COALESCE(gpus, '')", 'context': "array_to_string(contexts, ', ')",
              'status': 'status', 'why': "COALESCE(reason, '')"}
    picks = ('by', 'host', 'plan', 'status')
    if not isinstance(filters, dict):
        raise HTTPException(400, 'invalid job filters')
    for key, value in filters.items():
        if key not in fields or (key in picks and (not isinstance(value, list) or any(not isinstance(v, str) for v in value))) or (key not in picks and not isinstance(value, str)):
            raise HTTPException(400, 'invalid job filters')
    where, values = ['TRUE'], []
    for key, value in filters.items():
        if not value:
            continue
        if key == 'context':
            value = value.replace(',', '')
        if key == 'queued':
            values.append(tz)
        where.append(f'{fields[key]} = ANY(%s)' if key in picks else f"strpos(lower({fields[key]}), lower(%s)) > 0")
        values.append(value)
    for key in ('status', 'host_id'):
        if params.get(key):
            where.append(f'{key} = ANY(%s)')
            values.append(params[key].split(','))
    sort = params.get('sort', 'queued')
    direction = params.get('dir', 'desc')
    sorts = {**fields, 'queued': 'queued_at', 'context': 'contexts',
             'progress': "CASE WHEN status = 'done' THEN 1 ELSE COALESCE((progress->>'step_index')::numeric, 0) / GREATEST(1, COALESCE((progress->>'steps')::int, jsonb_array_length(steps))) END"}
    if sort not in sorts or direction not in ('asc', 'desc'):
        raise HTTPException(400, 'invalid job sorting')
    order = sorts[sort] if sort in ('queued', 'context', 'progress') else f'lower({sorts[sort]})'
    row = await (await conn.execute(f"""
        WITH host_rows AS MATERIALIZED (
            SELECT id, name, hardware->'gpus' AS gpus,
                   (SELECT jsonb_object_agg(e->>'name', e->'context') FROM jsonb_array_elements(COALESCE(hardware#>'{{catalog,engines}}', '[]')) e WHERE e->>'name' IS NOT NULL) AS contexts,
                   (SELECT e->>'context' FROM jsonb_array_elements(COALESCE(hardware#>'{{catalog,engines}}', '[]')) e WHERE e->>'configured' = 'true' LIMIT 1) AS default_context
            FROM hosts
        ), job_rows AS MATERIALIZED (
            SELECT j.*, h.name AS host, p.name AS plan, COALESCE(u.display_name, '') AS user_name,
                   COALESCE(r.engines, s.engines) AS engines, COALESCE(r.models, s.models) AS models,
                   COALESCE(r.contexts, CASE WHEN j.status IN ('queued', 'starting', 'running') THEN s.contexts END, ARRAY[]::int[]) AS contexts, s.gpus
            FROM jobs j JOIN host_rows h ON h.id = j.host_id LEFT JOIN plans p ON p.id = j.plan_id
            LEFT JOIN users u ON u.id = j.created_by_id
            LEFT JOIN (
                SELECT job_id, string_agg(DISTINCT NULLIF(engine, ''), ', ') AS engines,
                       string_agg(DISTINCT COALESCE(NULLIF(model, ''), NULLIF(family, '')), ', ') AS models,
                       array_agg(DISTINCT context ORDER BY context) FILTER (WHERE context > 0) AS contexts
                FROM runs WHERE job_id IS NOT NULL GROUP BY job_id
            ) r ON r.job_id = j.id
            LEFT JOIN LATERAL (
                SELECT string_agg(DISTINCT NULLIF(st#>>'{{params,engine}}', ''), ', ') AS engines,
                       string_agg(DISTINCT NULLIF(st#>>'{{params,model}}', ''), ', ') AS models,
                       array_agg(DISTINCT ctx.tokens ORDER BY ctx.tokens) FILTER (WHERE ctx.tokens > 0) AS contexts,
                       string_agg(DISTINCT gpu.label, '; ') AS gpus
                FROM jsonb_array_elements(j.steps) st
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN COALESCE(st#>>'{{params,engine}}', '') = '' THEN h.default_context
                           ELSE h.contexts->>(st#>>'{{params,engine}}') END AS context
                ) profile
                CROSS JOIN LATERAL (
                    SELECT CASE WHEN COALESCE(st#>>'{{params,context}}', profile.context) ~ '^[0-9]{{1,9}}$'
                           THEN COALESCE(st#>>'{{params,context}}', profile.context)::int END AS tokens
                ) ctx
                LEFT JOIN LATERAL (
                    SELECT string_agg(COALESCE(g->>'name', left(chosen.uuid, 12)), ' + ' ORDER BY chosen.ord) AS label
                    FROM jsonb_array_elements_text(COALESCE(st#>'{{params,gpus}}', '[]')) WITH ORDINALITY chosen(uuid, ord)
                    LEFT JOIN LATERAL (SELECT g FROM jsonb_array_elements(COALESCE(h.gpus, '[]')) g WHERE g->>'uuid' = chosen.uuid LIMIT 1) names ON TRUE
                ) gpu ON TRUE
            ) s ON TRUE
        ), filtered AS (SELECT * FROM job_rows WHERE {' AND '.join(where)})
        SELECT (SELECT count(*) FROM filtered) AS total,
               (SELECT COALESCE(jsonb_agg(to_jsonb(page)), '[]') FROM
                   (SELECT * FROM filtered ORDER BY {order} {direction} NULLS LAST, id DESC LIMIT %s OFFSET %s) page) AS jobs,
               (SELECT jsonb_build_object('by', array_agg(DISTINCT user_name ORDER BY user_name) FILTER (WHERE user_name <> ''),
                       'host', array_agg(DISTINCT host ORDER BY host),
                       'plan', array_agg(DISTINCT COALESCE(plan, trigger) ORDER BY COALESCE(plan, trigger)),
                       'status', array_agg(DISTINCT status ORDER BY status)) FROM job_rows) AS options
        """, values + [limit, offset])).fetchone()
    return row
