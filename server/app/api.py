"""REST API: runs, results, dashboards, exports, hosts, plans, jobs and schedules, and the live event stream."""
from .Send_Discord import Set_NotificationChoice
import csv
import io
import json
import secrets
import statistics
import zoneinfo
from .agent_update import Get_Build, Get_BuildVersion
from datetime import datetime, timezone
from uuid import UUID

from croniter import croniter
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field

from . import compare, dashboards, queries
from .Get_RunIdentity import (Get_GpuKey, Get_SetupKey, Get_SpeedProtocol, Get_TypicalRun, Group_SpeedRuns,
                              Is_OperationalTag, Is_ShortSpeed)
from .engine_keys import Remove_HostKeys
from .discovery_settings import Push_Discovery
from .cloud_runs import Validate_CloudQueue
from .auth import Check_Owner, Created_By_Id, Get_ClientIp, Get_TokenHash, Require_Auth, Require_Role, Write_Audit
from .events import Dump_Json, Send_Event
from .telemetry import Get_TelemetrySummary, Thin_Telemetry
from .stats import Get_RunStats
from .recovery_settings import Get_RecoverySettings, Get_EffectiveRecovery, Test_HostRecovery, LEGACY_CONNECTION_KEYS
from .testcatalog import CATALOG, STANDINGS_SETS, Test_Plan
from . import reference_checks as reference

router = APIRouter(prefix='/api', dependencies=[Depends(Require_Auth)])
public = APIRouter(prefix='/api')


def Json_Response(data, status=200):
    return Response(Dump_Json(data), status_code=status, media_type='application/json')


@public.get('/health')
async def Get_Health(request: Request):
    async with request.app.state.pool.connection() as conn:
        await conn.execute('SELECT 1')
    return {'status': 'ok'}


@router.get('/tests')
async def Get_Tests():
    return Json_Response(CATALOG)


@router.get('/filters')
async def Get_Filters(request: Request):
    async with request.app.state.pool.connection() as conn:
        return Json_Response(await queries.Get_FilterOptions(conn, dict(request.query_params)))


@router.get('/runs')
async def Get_Runs(request: Request, limit: int = 100, offset: int = 0):
    async with request.app.state.pool.connection() as conn:
        total, rows = await queries.Get_Runs(conn, dict(request.query_params), limit, offset)
    return Json_Response({'total': total, 'runs': rows})


def Get_ResultStats(run, scores, samples):
    measured = [s for s in samples if s['phase'] == 'measured']
    counts = {'sample_count': len(measured), 'successful_samples': sum(s['ok'] for s in measured)}
    scores = queries.Set_ResultFields(run, scores, counts)
    stats = Get_RunStats(measured if queries.Has_Result(run) or run['status'] == 'running' else [])
    return stats, scores


async def Read_RunDetail(conn, run_id, raw=False):
    run = await (await conn.execute(f'SELECT *, {queries.TEST_EXPR} AS test FROM runs WHERE id = %s', (run_id,))).fetchone()
    if run is None:
        raise HTTPException(404, 'run not found')
    if not raw:
        run.pop('raw', None)
    run['telemetry_summary'] = await Get_TelemetrySummary(conn, run_id)
    samples = await (await conn.execute('SELECT * FROM samples WHERE run_id = %s ORDER BY phase, seq', (run_id,))).fetchall()
    scores = await (await conn.execute(queries.SCORES_SQL, (run_id,))).fetchall()
    stats, scores = Get_ResultStats(run, scores, samples)
    host = await (await conn.execute('SELECT name, os, arch, hardware FROM hosts WHERE id = %s', (run['host_id'],))).fetchone() if run['host_id'] else None
    outages = await (await conn.execute('SELECT id, started_at, ended_at, cycles FROM outages WHERE run_id = %s', (run_id,))).fetchall()
    job = await (await conn.execute('SELECT status FROM jobs WHERE id = %s', (run['job_id'],))).fetchone() if run['job_id'] else None
    run['job_status'] = job['status'] if job else None
    if not queries.Has_Result(run) and run['status'] != 'running':
        for sample in samples:
            sample.update(decode_tps=None, prefill_tps=None)
    detail = {'run': run, 'stats': stats, 'samples': samples, 'quality': scores, 'host': host, 'outages': outages}
    if run['kind'] == 'speed':
        detail['related_quality'], detail['related_quality_reason'] = await dashboards.Get_RunQuality(conn, run)
    return detail


@router.get('/runs/{run_id}')
async def Get_Run(request: Request, run_id: str, raw: bool = False):
    async with request.app.state.pool.connection() as conn:
        return Json_Response(await Read_RunDetail(conn, run_id, raw))


class RunAnnotation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: UUID
    exclusion_reason: str | None = Field(default=None, max_length=2000)
    note: str | None = Field(default=None, max_length=2000)


@router.patch('/runs/annotations')
async def Set_RunAnnotations(request: Request, updates: list[RunAnnotation] = Body(min_length=1, max_length=1000),
                             principal=Depends(Require_Role('admin'))):
    ids = {entry.id for entry in updates}
    if len(ids) != len(updates):
        raise HTTPException(422, 'each run may appear once')
    changes = {entry.id: {k: (v.strip() or None) if v else None
                          for k, v in entry.model_dump(exclude_unset=True, exclude={'id'}).items()} for entry in updates}
    if not all(changes.values()):
        raise HTTPException(422, 'supply an exclusion reason or note')
    async with request.app.state.pool.connection() as conn, conn.transaction():
        rows = await (await conn.execute(
            'SELECT id, exclusion_reason, note FROM runs WHERE id = ANY(%s) ORDER BY id FOR UPDATE', (list(ids),))).fetchall()
        if len(rows) != len(ids):
            raise HTTPException(404, 'one or more runs were not found')
        updated = []
        for row in rows:
            fields = changes[row['id']]
            before = {field: row[field] for field in fields}
            updated.append({**row, **fields})
            if before == fields:
                continue
            await conn.execute('UPDATE runs SET exclusion_reason = %s, note = %s WHERE id = %s',
                               (updated[-1]['exclusion_reason'], updated[-1]['note'], row['id']))
            await Write_Audit(conn, principal, 'run.annotations', str(row['id']), {'before': before, 'after': fields}, Get_ClientIp(request))
    return Json_Response({'runs': updated})


async def Queue_JobCopy(request: Request, conn, source, target, cloud_confirmed=False):
    if source['status'] in ('queued', 'running'):
        raise HTTPException(409, 'This job is already in progress')
    problems = Test_Plan(source['steps'])
    if problems:
        raise HTTPException(422, problems)
    steps, estimate = await Validate_CloudQueue(conn, source['host_id'], source['steps'], confirmed=cloud_confirmed is True)
    row = await (await conn.execute(
        """INSERT INTO jobs (plan_id, host_id, trigger, steps, created_by_id, cloud_confirmed)
           VALUES (%s, %s, 'manual', %s, %s, %s) RETURNING *""",
        (source['plan_id'], source['host_id'], Jsonb(steps), Created_By_Id(request.state.principal), estimate['cloud']))).fetchone()
    await Send_Event(conn, 'job.queued', host_id=source['host_id'], payload={'job_id': row['id'], 'by': Created_By_Id(request.state.principal)})
    await Write_Audit(conn, request.state.principal, 'job.rerun', target, {'job_id': str(row['id']), 'source_job_id': str(source['id'])}, Get_ClientIp(request))
    return row


@router.delete('/runs/{run_id}', dependencies=[Depends(Require_Role('operator'))])
async def Delete_Run(request: Request, run_id: str):
    """Delete one run with its samples, scores and telemetry. This cannot be undone, so a run that is still going is refused."""
    async with request.app.state.pool.connection() as conn:
        run = await (await conn.execute('SELECT r.id, r.status, r.host_name, r.family, r.kind, j.created_by_id AS owner FROM runs r LEFT JOIN jobs j ON j.id = r.job_id WHERE r.id = %s', (run_id,))).fetchone()
        if run is None:
            raise HTTPException(404, 'run not found')
        Check_Owner(request.state.principal, run['owner'])   # a run belongs to whoever queued its job
        if run['status'] == 'running':
            raise HTTPException(409, 'the run is still going; stop its job first')
        await conn.execute('DELETE FROM runs WHERE id = %s', (run_id,))
        await Write_Audit(conn, request.state.principal, 'run.deleted', run_id, {'kind': run['kind'], 'host': run['host_name'], 'family': run['family'], 'status': run['status']}, Get_ClientIp(request))
        await Send_Event(conn, 'run.deleted', payload={'run_id': run_id})
        await conn.commit()
    return {'ok': True}


@router.post('/runs/{run_id}/rerun', status_code=201, dependencies=[Depends(Require_Role('operator'))])
async def Rerun_Run(request: Request, run_id: str, body: dict = Body(default={})):
    async with request.app.state.pool.connection() as conn:
        source = await (await conn.execute(
            """SELECT j.id, j.host_id, j.plan_id, j.steps, j.status FROM runs r
               LEFT JOIN jobs j ON j.id = r.job_id WHERE r.id = %s""", (run_id,))).fetchone()
        if source is None:
            raise HTTPException(404, 'run not found')
        if source['id'] is None:
            raise HTTPException(409, 'This run has no saved test plan to repeat')
        row = await Queue_JobCopy(request, conn, source, run_id, body.get('cloud_confirmed'))
        await conn.commit()
    return Json_Response(row, 201)


@router.post('/jobs/{job_id}/rerun', status_code=201, dependencies=[Depends(Require_Role('operator'))])
async def Rerun_Job(request: Request, job_id: str, body: dict = Body(default={})):
    async with request.app.state.pool.connection() as conn:
        source = await (await conn.execute('SELECT id, host_id, plan_id, steps, status FROM jobs WHERE id = %s', (job_id,))).fetchone()
        if source is None:
            raise HTTPException(404, 'job not found')
        row = await Queue_JobCopy(request, conn, source, job_id, body.get('cloud_confirmed'))
        await conn.commit()
    return Json_Response(row, 201)


@router.get('/runs/{run_id}/telemetry')
async def Get_Telemetry(request: Request, run_id: str, max_points: int = Query(600, ge=1)):
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            'SELECT ts, device, metric, value FROM telemetry WHERE run_id = %s ORDER BY ts, device, metric',
            (run_id,),
        )).fetchall()
    return Json_Response({'points': Thin_Telemetry(rows, max_points), 'total': len(rows)})


async def Read_Comparison(conn, run_ids, host=''):
    out = []
    for run_id in run_ids[:10]:
        run = await (await conn.execute(
            f'SELECT {queries.LIST_COLUMNS}, host_id, settings, hardware FROM runs WHERE id = %s', (run_id,))).fetchone()
        if run is None:
            continue
        samples = await (await conn.execute('SELECT * FROM samples WHERE run_id = %s', (run_id,))).fetchall()
        scores = await (await conn.execute(
            "SELECT set_name, correct, total, percent, extra->'truncated' AS truncated, extra->'unreadable' AS unreadable, extra FROM quality_scores WHERE run_id = %s",
            (run_id,))).fetchall()
        run['telemetry_summary'] = await Get_TelemetrySummary(conn, run_id)
        stats, scores = Get_ResultStats(run, scores, samples)
        out.append({'run': run, 'stats': stats, 'quality': scores})
    return await compare.Get_ComparisonResults(conn, out, host)


@router.get('/compare')
async def Get_Comparison(request: Request, ids: str = '', host: str = ''):
    async with request.app.state.pool.connection() as conn:
        return Json_Response(await Read_Comparison(conn, [i for i in ids.split(',') if i], host))


@router.get('/quality-hosts')
async def Get_QualityHosts(request: Request):
    async with request.app.state.pool.connection() as conn:
        return Json_Response(await dashboards.Get_QualityHosts(conn))


@router.get('/standings')
async def Get_StandingsView(request: Request, set: str, thinking: str = 'off', host: str = '', hosts: str = ''):
    """One set's current test version: every model's newest counted result, each compared with the best on the same questions."""
    if set not in STANDINGS_SETS or thinking not in ('off', 'on'):
        raise HTTPException(422, f"set must be one of {', '.join(STANDINGS_SETS)} and thinking off or on")
    async with request.app.state.pool.connection() as conn:
        return Json_Response(await compare.Get_Standings(conn, set, thinking, host, hosts))


@router.get('/dashboards/tradeoff')
async def Get_TradeoffDashboard(request: Request):
    params = dict(request.query_params)
    if 'include_shared' not in params and 'shared_excluded' not in params:
        params['include_shared'] = 'false'
    async with request.app.state.pool.connection() as conn:
        return Json_Response(await dashboards.Get_Tradeoff(conn, params))


async def Read_ExploreSpeed(conn, family, quantisation, include_shared, user, max_prompt=None):
    rows = await dashboards.Read_SpeedRuns(conn, {'family': family, 'quantisation': quantisation, 'user': user}, max_prompt=max_prompt)
    shared = [r for r in rows if dashboards.Is_Shared(r)]
    return [r for r in rows if include_shared or not dashboards.Is_Shared(r)], len(shared) if not include_shared else 0


def Get_ExploreSpeedRow(run):
    return {**{k: run[k] for k in ('id', 'host_name', 'engine', 'engine_version', 'gpu_mode', 'context', 'prompt_tokens',
                                    'quantisation', 'concurrent_models', 'prefill_tps', 'request_seconds')},
            'decode_tps': run['tps'], 'test': Get_SpeedProtocol(run)[0], 'speculation': Get_SpeedProtocol(run)[-1]}


@router.get('/dashboards/context-scaling')
async def Get_ContextScaling(request: Request, family: str, quantisation: str = '', include_shared: bool = False, user: str = ''):
    async with request.app.state.pool.connection() as conn:
        rows, shared_excluded = await Read_ExploreSpeed(conn, family, quantisation, include_shared, user)
    keys = {}
    points = []
    for row in rows:
        if row['successful_samples'] < 2 or row['tps'] is None:
            continue
        test, _, output, timing, speculation = Get_SpeedProtocol(row)
        key = Get_SetupKey(row), test, output, timing, speculation
        points.append({**Get_ExploreSpeedRow(row), 'series': keys.setdefault(key, len(keys))})
    return Json_Response({'family': family, 'points': points, 'shared_excluded': shared_excluded,
                          'note': 'Prompt length measures the input. Context is the capacity reserved by the server.'})


@router.get('/dashboards/hardware')
async def Get_HardwareComparison(request: Request, family: str, quantisation: str = '', include_shared: bool = False, user: str = ''):
    async with request.app.state.pool.connection() as conn:
        rows, shared_excluded = await Read_ExploreSpeed(conn, family, quantisation, include_shared, user, max_prompt=2000)
    results = []
    for runs in Group_SpeedRuns(r for r in rows if Is_ShortSpeed(r)).values():
        typical = Get_TypicalRun(runs)
        result = {**Get_ExploreSpeedRow(typical), 'runs': len(runs), 'max_concurrent': typical['concurrent_models']}
        for key, output in (('tps', 'decode_tps'), ('prefill_tps', 'prefill_tps'), ('request_seconds', 'request_seconds')):
            values = [r[key] for r in runs if r[key] is not None]
            result[output] = statistics.median(values) if values else None
        results.append(result)
    return Json_Response({'family': family, 'rows': sorted(results, key=lambda row: -row['decode_tps']),
                          'shared_excluded': shared_excluded})


def Tag_Balance(scored):
    """Best (score, point) per model for a task tag, using quality times speed scaled to the best in the tag."""
    usable = [p for p in scored if p.get('quality') and p.get('tps')]
    top_q, top_t = max((p['quality'] for p in usable), default=0), max((p['tps'] for p in usable), default=0)
    best = {}
    for p in usable:
        key = Get_ModelKey(p)
        score = (p['quality'] / top_q) * (p['tps'] / top_t)
        if key not in best or score > best[key][0]:
            best[key] = (score, p)
    return list(best.values())


def Get_ModelKey(p):
    """What a contest ranks: a model and quantisation, and its machine when several machines are pooled."""
    return (p['family'], p['quantisation'], p.get('host'), p.get('point_id'))


def Get_ModelFields(key):
    return dict(zip(('family', 'quantisation', 'host', 'point_id'), key))


def Balanced_Scores(points):
    """The Tag_Balance score of each model and quantisation, averaged over the tags it appears in, with how many tags that is. A model that is merely second at both beats one
    that is first at one and poor at the other."""
    scores = {}
    for tag in {t for p in points for t in p['tags'] if not Is_OperationalTag(t)}:
        pairs = Tag_Balance([p for p in points if tag in p['tags']])
        if len(pairs) < 2:   # a tag with one model holds no contest
            continue
        for score, p in pairs:
            scores.setdefault(Get_ModelKey(p), {})[tag] = score
    return {k: (sum(v.values()) / len(v), len(v)) for k, v in scores.items()}   # (average score, tags scored in)


def Count_Wins(results, points=None):
    """The overall leader. With `points` (every scored model) it is the best all-rounder by Balanced_Scores; the contest wins stay as detail and break
    ties. Without `points` it is the model that wins the most contests. Each task tag holds two contests, best quality and fastest, and a contest only
    counts when at least two models took part (a lone model wins nothing). Ties are broken by quality wins, then speed wins, then name."""
    table = {}
    for r in results:
        for kind, field, entrants in (('quality', 'best_quality', r['scored']), ('speed', 'fastest', r['scored'] + r['unscored'])):
            if r[field] is None or entrants < 2:
                continue
            p = r[field]
            row = table.setdefault(Get_ModelKey(p), {**Get_ModelFields(Get_ModelKey(p)), 'quality_wins': 0, 'speed_wins': 0, 'tags_won': []})
            row[kind + '_wins'] += 1
            row['tags_won'].append(f"{r['tag']} ({kind})")
    scores = Balanced_Scores(points) if points else {}
    tag_count = max((n for _, n in scores.values()), default=0)   # tags with a contest; a model scored in all of them suits every tag
    for key in scores:   # a balanced model may win no contest at all
        table.setdefault(key, {**Get_ModelFields(key), 'quality_wins': 0, 'speed_wins': 0, 'tags_won': []})
    for key, w in table.items():
        w['wins'] = w['quality_wins'] + w['speed_wins']
        if scores:
            avg, n = scores.get(key, (0.0, 0))
            w['score'], w['tags_scored'], w['suits_all'] = round(avg, 3), n, n == tag_count and n > 0
    ranked = sorted(table.values(), key=lambda w: (not w.get('suits_all', False), -w.get('score', 0), -w['wins'], -w['quality_wins'], -w['speed_wins'], w['family'], w['quantisation'], w.get('host') or ''))
    contests = sum(1 for r in results for field, n in (('best_quality', r['scored']), ('fastest', r['scored'] + r['unscored'])) if r[field] is not None and n >= 2)
    tied = len(ranked) > 1 and (ranked[0].get('score') == ranked[1].get('score')) and ranked[0]['wins'] == ranked[1]['wins'] and ranked[0]['quality_wins'] == ranked[1]['quality_wins']
    return {'contests': contests, 'leaders': ranked, 'tied': tied, 'tags': tag_count}


LEADER_RULES = {'readable_tps': 20, 'quality_margin': 5}   # 20 tokens/s is the chart's slower-than-you-read line; the margin is in quality points


def Get_Leaders(points):
    """Two answers to which is best, because quality against speed is a judgement. `quality`: the highest quality among models at a readable speed.
    `speed`: the fastest model whose quality is within `quality_margin` points of the best scored. Each carries its measured point for the caveats."""
    scored = [p for p in points if p.get('quality') is not None and p.get('tps')]
    readable = [p for p in scored if p['tps'] >= LEADER_RULES['readable_tps']] or scored   # if nothing is readable, rank them all rather than show nothing
    best = max((p['quality'] for p in scored), default=0)
    close = [p for p in scored if p['quality'] >= best - LEADER_RULES['quality_margin']]
    pick = lambda pool, key: max(pool, key=key, default=None)
    named = lambda p: {**Get_ModelFields(Get_ModelKey(p)), 'point': p} if p else None
    return {'quality': named(pick(readable, lambda p: (p['quality'], p['tps']))), 'speed': named(pick(close, lambda p: (p['tps'], p['quality'])))}


def Rank_Recommendations(data):
    all_points = [p for p in data['points'] + data['unscored'] if p.get('rankable', True)]
    ranked = dashboards.Get_RankingPoints(data['points'])
    tags = sorted({t for p in all_points for t in p['tags'] if not Is_OperationalTag(t)})
    out = []
    for tag in tags:
        scored = [p for p in ranked if tag in p['tags']]
        every = [p for p in all_points if tag in p['tags']]
        scored_models = {Get_ModelKey(p) for p in scored}
        models = {Get_ModelKey(p) for p in every}
        balanced = max(Tag_Balance(scored), key=lambda sp: sp[0], default=None)   # the best all-rounder for this tag
        out.append({'tag': tag, 'recommended': {**balanced[1], 'balanced': round(balanced[0], 3)} if balanced else None, 'best_quality': max(scored, key=lambda p: p['quality']) if scored else None,
                    'fastest': max(every, key=lambda p: p['tps']) if every else None, 'scored': len(scored_models), 'unscored': len(models - scored_models)})
    return out


@router.get('/dashboards/recommendations')
async def Get_Recommendations(request: Request, include_shared: bool = False, gpu_mode: str = '', ram: str = '', user: str = '', quantisation: str = '', thinking: str = 'off', host: str = '', hosts: str = '', model_family: str = ''):
    """Task recommendations and leaders, ranked separately for each selected host."""
    async with request.app.state.pool.connection() as conn:
        return Json_Response(await Read_Recommendations(conn, host, include_shared, gpu_mode, ram, user, quantisation, thinking, hosts, model_family))


async def Read_Recommendations(conn, host='', include_shared=False, gpu_mode='', ram='', user='', quantisation='', thinking='off', hosts='', model_family=''):
    from .Get_ReferenceRecommendations import Get_ReferenceRecommendations

    base = {'thinking': thinking, 'include_shared': str(include_shared).lower(), 'ram': ram, 'user': user, 'quantisation': quantisation, 'model_family': model_family}
    modes = await (await conn.execute(
        """SELECT DISTINCT gpu_mode AS mode, host_id, host_name, settings->'gpus' AS gpus, hardware->'gpus' AS inventory FROM runs WHERE kind = 'speed' AND status = 'complete'
           AND nullif(gpu_mode, '') IS NOT NULL AND lower(gpu_mode) <> 'cloud' ORDER BY mode""")).fetchall()
    if gpu_mode and not any(r['mode'].lower() in gpu_mode.lower().split(',') for r in modes):
        raise HTTPException(404, 'no results for that GPU setup')

    async def Calculate(machines, read):
        ids = [m['id'] for m in machines]
        setups = {}
        for row in modes:
            if row['host_id'] in ids:
                mode = row['mode']
                key = (row['host_id'], Get_GpuKey({'gpu_mode': mode, 'host_name': row['host_name'],
                                                  'hardware': {'gpus': row['inventory']}, 'settings': {'gpus': row['gpus']}}))
                variants = setups.setdefault(key, [])
                if mode not in variants:
                    variants.append(mode)
        chosen = ','.join(v for variants in setups.values() if any(m.lower() in gpu_mode.lower().split(',') for m in variants) for v in variants)
        # A GPU filter for another host must yield no matches on this host.
        data = await read({**base, 'gpu_mode': chosen or gpu_mode})
        out = Rank_Recommendations(data)
        gpu_leaders = []
        for key, variants in setups.items():
            gdata = await read({**base, 'gpu_mode': ','.join(variants), 'gpu_key': key})
            rows = Rank_Recommendations(gdata)
            wins = Count_Wins(rows, dashboards.Get_RankingPoints(gdata['points']))
            gpu_leaders.append({'gpu_mode': variants[0], 'contests': wins['contests'], 'leader': wins['leaders'][0] if wins['leaders'] else None,
                                'models': len({(p['family'], p['quantisation']) for r in rows for p in (r['best_quality'], r['fastest']) if p})})
        ram_options = [r['v'] for r in await (await conn.execute(
            f"""SELECT DISTINCT v FROM (SELECT {queries.RAM_EXPR} AS v FROM runs
                WHERE kind = 'speed' AND status = 'complete' AND host_id = ANY(%s)) x WHERE v IS NOT NULL ORDER BY v""",
            (ids,))).fetchall()]
        reference_tasks = []
        for machine in machines:   # ranked inside each machine, then listed together
            tasks = await Get_ReferenceRecommendations(conn, machine['id'], quantisation, model_family)
            for task in tasks:
                for profile in task['profiles']:
                    if hosts:
                        profile['machine'] = machine['name']
            if reference_tasks:
                for total, task in zip(reference_tasks, tasks):
                    total['profiles'] += task['profiles']
            else:
                reference_tasks = tasks
        return {'results': out, 'thinking': data['thinking'], 'overall': Count_Wins(out, dashboards.Get_RankingPoints(data['points'])),
                'leaders': Get_Leaders(dashboards.Get_RankingPoints(data['points'])), 'leader_rules': LEADER_RULES, 'sets_total': data['sets_total'],
                'gpu': gpu_mode, 'ram': ram, 'ram_options': ram_options, 'gpu_leaders': gpu_leaders,
                'shared_excluded': data['shared_excluded'], 'reference_tasks': reference_tasks}

    if hosts:
        machines = await dashboards.Resolve_Selection(conn, hosts)
        parts = [{'host': machine, **await Calculate([machine], lambda params: dashboards.Get_HostTradeoff(
            conn, machine['id'], params, include_related=False))} for machine in machines]
        return {'machines': machines, **(parts[0] if len(parts) == 1 else {}), 'hosts': parts}
    return await dashboards.Group_QualityResults(conn, host, lambda host_id: Calculate(
        [{'id': host_id}], lambda params: dashboards.Get_HostTradeoff(conn, host_id, params, include_related=False)))


@router.get('/dashboards/reference-archive')
async def Get_ReferenceArchive(request: Request, quantisation: str = '', model_family: str = ''):
    from .Get_ReferenceRecommendations import Get_ReferenceRecommendations

    async with request.app.state.pool.connection() as conn:
        return Json_Response(await Get_ReferenceRecommendations(conn, None, quantisation, model_family))


@router.get('/dashboards/stability')
async def Get_Stability(request: Request, days: int = 90):
    async with request.app.state.pool.connection() as conn:
        outages = await (await conn.execute(
            """SELECT o.id, h.name AS host, o.started_at, o.ended_at, o.cycles, o.run_id, o.note,
                      EXTRACT(EPOCH FROM (COALESCE(o.ended_at, now()) - o.started_at)) AS seconds
               FROM outages o JOIN hosts h ON h.id = o.host_id WHERE o.started_at >= now() - make_interval(days => %s) ORDER BY o.started_at DESC""", (days,))).fetchall()
        jobs = await (await conn.execute(
            """SELECT j.id, h.name AS host, j.status, j.reason, j.finished_at FROM jobs j JOIN hosts h ON h.id = j.host_id
               WHERE j.status IN ('interrupted', 'failed', 'missed', 'skipped') AND j.queued_at >= now() - make_interval(days => %s) ORDER BY j.queued_at DESC LIMIT 200""", (days,))).fetchall()
    return Json_Response({'outages': outages, 'jobs': jobs})


def Flatten_Run(run):
    medians = (run.get('summary') or {}).get('medians') or {}
    return {'id': run['id'], 'kind': run['kind'], 'status': run['status'], 'host': run['host_name'], 'engine': run['engine'], 'engine_version': run['engine_version'],
            'family': run['family'], 'model': run['model'], 'quantisation': run['quantisation'], 'gpu_mode': run['gpu_mode'], 'context': run['context'],
            'prompt_tokens': run['prompt_tokens'], 'tags': ';'.join(run['tags'] or []), 'finished_at': run['finished_at'],
            'decode_tokens_per_second': medians.get('decode_tokens_per_second'), 'prefill_tokens_per_second': medians.get('prefill_tokens_per_second'),
            'request_seconds': medians.get('request_seconds'), 'test': run.get('test'), 'size': run.get('size'),
            'score': run.get('score'), 'quality': run.get('quality'), 'method_id': run.get('method_id'),
            'thinking': run.get('thinking'), 'sample_count': run.get('sample_count'), 'successful_samples': run.get('successful_samples'),
            'validity': (run['summary'] or {}).get('validity'), 'exclusion_reason': run.get('exclusion_reason'), 'note': run.get('note')}


@router.get('/export/runs.{fmt}')
async def Export_Runs(request: Request, fmt: str):
    if fmt not in ('csv', 'json'):
        raise HTTPException(404, 'use .csv or .json')
    async with request.app.state.pool.connection() as conn:
        _, rows = await queries.Get_Runs(conn, dict(request.query_params), limit=5000)
    flat = [Flatten_Run(r) for r in rows]
    if fmt == 'json':
        return Response(Dump_Json(flat), media_type='application/json', headers={'Content-Disposition': 'attachment; filename="runs.json"'})
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(Flatten_Run({'id': '', 'kind': '', 'status': '', 'host_name': '', 'engine': '', 'engine_version': '', 'family': '', 'model': '',
                                                               'quantisation': '', 'gpu_mode': '', 'context': '', 'prompt_tokens': '', 'tags': [], 'finished_at': '', 'summary': {}}).keys()))
    writer.writeheader()
    writer.writerows([{k: ('' if v is None else Dump_Json(v) if isinstance(v, (dict, list)) else v) for k, v in r.items()} for r in flat])
    return Response(out.getvalue(), media_type='text/csv', headers={'Content-Disposition': 'attachment; filename="runs.csv"'})


@router.get('/events')
async def Stream_Events(request: Request, last_id: int | None = None):
    header = request.headers.get('last-event-id')
    start = int(header) if header and header.isdigit() else last_id

    async def frames():
        async for frame in request.app.state.hub.Watch(start):
            if await request.is_disconnected():
                break
            yield frame
    return StreamingResponse(frames(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


# ---- hosts -----------------------------------------------------------------------------------------------------------------------------

@router.get('/hosts')
async def Get_Hosts(request: Request):
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            """SELECT h.id, h.name, h.os, h.arch, h.status, h.last_seen, h.hardware, h.profile,
                      (SELECT count(*) FROM jobs j WHERE j.host_id = h.id AND j.status = 'queued') AS queued,
                      (SELECT id FROM jobs j WHERE j.host_id = h.id AND j.status = 'running' LIMIT 1) AS running_job,
                      EXISTS (SELECT 1 FROM outages o WHERE o.host_id = h.id AND o.ended_at IS NULL) AS in_outage
               FROM hosts h ORDER BY h.name""")).fetchall()
        recovery = await Get_RecoverySettings(conn)
    for r in rows:
        r['online'] = request.app.state.agents.Is_Online(r['id'])
        effective = Get_EffectiveRecovery(recovery, r['profile'])
        effective['power'] = {k: v for k, v in effective['power'].items() if k not in LEGACY_CONNECTION_KEYS}
        r['effective_recovery'] = effective
        build = Get_Build(r['os'], r['arch'])
        r['update_available'] = bool(build and ((r['hardware'] or {}).get('agent') or {}).get('sha256') != build[1])
        r['latest_agent_version'] = Get_BuildVersion() if build else None
    return Json_Response(rows)


@router.get('/hosts/{host_id}/reference', dependencies=[Depends(Require_Role('admin'))])
async def Get_HostReference(request: Request, host_id: UUID):
    async with request.app.state.pool.connection() as conn:
        host = await reference.Get_ReferenceHost(conn, host_id)
        if host is None:
            raise HTTPException(404, 'host not found')
    return Json_Response({'reference': host['reference'], 'reference_state': host['reference_state']})


@router.put('/hosts/{host_id}/reference', dependencies=[Depends(Require_Role('admin'))])
async def Set_HostReference(request: Request, host_id: UUID, body: dict = Body(...)):
    async with request.app.state.pool.connection() as conn:
        host = await reference.Get_ReferenceHost(conn, host_id, lock=True)
        if host is None:
            raise HTTPException(404, 'host not found')
        config = reference.Validate_Reference(body.get('reference', body), host['hardware'] or {})
        state = host['reference_state']
        if config != host['reference']:
            await conn.execute('UPDATE hosts SET reference = %s WHERE id = %s', (Jsonb(config) if config else None, host_id))
            if config:
                state = await reference.Queue_Reference(conn, host_id, {**host, 'reference': config}, force=True,
                                                        created_by=Created_By_Id(request.state.principal))
            else:
                await reference.Stop_QueuedReference(conn, host_id, (state or {}).get('job_id'))
                state = await reference.Set_ReferenceState(conn, host_id, None)
        await Write_Audit(conn, request.state.principal, 'host.reference', str(host_id), {'reference': config}, Get_ClientIp(request))
    return Json_Response({'reference': config, 'reference_state': state})


@router.post('/hosts/{host_id}/reference/check', dependencies=[Depends(Require_Role('admin'))])
@router.post('/hosts/{host_id}/reference/accept', dependencies=[Depends(Require_Role('admin'))])
async def Invoke_HostReference(request: Request, host_id: UUID):
    accept = request.url.path.endswith('/accept')
    async with request.app.state.pool.connection() as conn:
        host = await reference.Get_ReferenceHost(conn, host_id, lock=True)
        if host is None:
            raise HTTPException(404, 'host not found')
        if not host['reference']:
            raise HTTPException(409, 'configure a reference check first')
        state = host['reference_state'] or {}
        if state.get('status') == 'checking':
            raise HTTPException(409, 'a reference check is already queued or running')
        if accept:
            if not state.get('job_id'):
                raise HTTPException(409, 'run a reference check first')
            state, reason = await reference.Check_ReferenceRuns(conn, host_id, host, accept=True)
            if reason:
                raise HTTPException(409, reason)
            state = await reference.Complete_Reference(conn, host_id, state)
        else:
            state = await reference.Queue_Reference(conn, host_id, host, force=True, created_by=Created_By_Id(request.state.principal))
        action = 'host.reference.accepted' if accept else 'host.reference.check'
        await Write_Audit(conn, request.state.principal, action, str(host_id), {'job_id': state['job_id']}, Get_ClientIp(request))
    return Json_Response({'reference': host['reference'], 'reference_state': state})


@router.post('/hosts', status_code=201, dependencies=[Depends(Require_Role('admin'))])
async def Add_Host(request: Request, body: dict = Body(...)):
    name = (body.get('name') or '').strip()
    if not name:
        raise HTTPException(422, 'name is required')
    token = 'rml_' + secrets.token_urlsafe(32)
    async with request.app.state.pool.connection() as conn:
        try:
            row = await (await conn.execute('INSERT INTO hosts (name, token_hash) VALUES (%s, %s) RETURNING id', (name, Get_TokenHash(token)))).fetchone()
        except Exception:
            raise HTTPException(409, 'a host with that name already exists')
        await Send_Event(conn, 'host.added', host_id=row['id'], payload={'host': name})
        await Write_Audit(conn, request.state.principal, 'host.added', name, ip=Get_ClientIp(request))
        await conn.commit()
    return Json_Response({'id': row['id'], 'name': name, 'token': token, 'note': 'This token is shown once. Store it in the agent configuration.'}, 201)


@router.patch('/hosts/{host_id}/profile', dependencies=[Depends(Require_Role('admin'))])
async def Update_HostProfile(request: Request, host_id: str, body: dict = Body(...)):
    """Merge settings (maintenance, watchdog, power control, engine profiles). Secrets such as tokens are never stored here."""
    for key in body:
        if 'token' in key.lower() or 'password' in key.lower():
            raise HTTPException(422, 'secrets are not stored in the database; use an environment variable or secret file and name it')
    async with request.app.state.pool.connection() as conn:
        existing = await (await conn.execute('SELECT profile FROM hosts WHERE id = %s FOR UPDATE', (host_id,))).fetchone()
        if existing is None:
            raise HTTPException(404, 'host not found')
        if 'probe_listeners' in body and body['probe_listeners'] is not None and not isinstance(body['probe_listeners'], bool):
            raise HTTPException(422, 'probe_listeners must be true, false or null')
        body = Test_HostRecovery(body, existing['profile'] or {})
        row = await (await conn.execute('UPDATE hosts SET profile = profile || %s WHERE id = %s RETURNING profile', (Jsonb(body), host_id))).fetchone()
        if row is None:
            raise HTTPException(404, 'host not found')
        await Send_Event(conn, 'host.updated', host_id=host_id, payload={'profile': row['profile']})
        await Write_Audit(conn, request.state.principal, 'host.profile', host_id, {'keys': list(body.keys())}, Get_ClientIp(request))
        await conn.commit()
        if 'probe_listeners' in body:
            await Push_Discovery(request.app, conn, host_id, row['profile'])
    return Json_Response(row['profile'])


@router.post('/hosts/{host_id}/power/selftest', dependencies=[Depends(Require_Role('admin'))])
async def Run_SelfTest(request: Request, host_id: str):
    """Toggle the plug's LED switch off and on through Home Assistant to prove control and notification work. Never switches power."""
    from .watchdog import Run_PowerSelfTest
    async with request.app.state.pool.connection() as conn:
        host = await (await conn.execute('SELECT id, name, profile FROM hosts WHERE id = %s', (host_id,))).fetchone()
        if host is None:
            raise HTTPException(404, 'host not found')
        result = await Run_PowerSelfTest(request.app, host)
        await Send_Event(conn, 'host.power_selftest', host_id=host['id'], payload={'host': host['name'], 'ok': result['ok'], 'error': result['error']})
        await Write_Audit(conn, request.state.principal, 'host.power_selftest', host['name'], {'ok': result['ok']}, Get_ClientIp(request))
        await conn.commit()
    return Json_Response(result)


@router.get('/hosts/{host_id}/results-count')
async def Get_HostResultsCount(request: Request, host_id: str):
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute('SELECT count(*) AS n FROM runs WHERE host_id = %s', (host_id,))).fetchone()
    return Json_Response({'count': row['n']})


@router.post('/hosts/{host_id}/uninstall', dependencies=[Depends(Require_Role('admin'))])
async def Uninstall_Host(request: Request, host_id: str):
    async with request.app.state.pool.connection() as conn:
        host = await (await conn.execute('SELECT name FROM hosts WHERE id = %s', (host_id,))).fetchone()
        if host is None:
            raise HTTPException(404, 'host not found')
        online = request.app.state.agents.Is_Online(host_id)
        if online:
            await request.app.state.agents.Send(host_id, {'type': 'uninstall'})
            sent = True
        else:
            sent = False
        await Write_Audit(conn, request.state.principal, 'host.uninstall', host['name'], {'sent': sent}, ip=Get_ClientIp(request))
        await conn.commit()
    if not online:
        raise HTTPException(409, 'The agent is offline')
    return Json_Response({'sent': True}, 202)


@router.delete('/hosts/{host_id}', dependencies=[Depends(Require_Role('admin'))])
async def Remove_Host(request: Request, host_id: str, delete_results: bool = False):
    from fastapi import Response
    async with request.app.state.pool.connection() as conn:
        host = await (await conn.execute('SELECT name FROM hosts WHERE id = %s', (host_id,))).fetchone()
        if host is None:
            raise HTTPException(404, 'host not found')
        if delete_results:
            row = await (await conn.execute('SELECT count(*) AS n FROM runs WHERE host_id = %s', (host_id,))).fetchone()
            runs_deleted = row['n']
            await conn.execute('DELETE FROM runs WHERE host_id = %s', (host_id,))
        else:
            runs_deleted = 0
        await conn.execute('DELETE FROM hosts WHERE id = %s', (host_id,))
        Remove_HostKeys(host_id)   # its engine keys go with it
        await Write_Audit(conn, request.state.principal, 'host.removed', host['name'], {'runs_deleted': runs_deleted, 'delete_results': delete_results}, ip=Get_ClientIp(request))
        await conn.commit()
    if delete_results:
        return Json_Response({'removed': True, 'runs_deleted': runs_deleted})
    return Response(status_code=204)


# ---- plans, jobs, schedules --------------------------------------------------------------------------------------------------------------

@router.get('/plans')
async def Get_Plans(request: Request):
    async with request.app.state.pool.connection() as conn:
        return Json_Response(await (await conn.execute('SELECT * FROM plans ORDER BY created_at DESC')).fetchall())


@router.post('/plans', status_code=201, dependencies=[Depends(Require_Role('operator'))])
async def Add_Plan(request: Request, body: dict = Body(...)):
    problems = Test_Plan(body.get('steps'), template=body.get('template') is True)
    if problems or not (body.get('name') or '').strip():
        raise HTTPException(422, problems or ['name is required'])
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute('INSERT INTO plans (name, steps, created_by_id, is_template) VALUES (%s, %s, %s, %s) RETURNING *', (body['name'].strip(), Jsonb(body['steps']), Created_By_Id(request.state.principal), body.get('template') is True))).fetchone()
        await Write_Audit(conn, request.state.principal, 'plan.created', row['name'], ip=Get_ClientIp(request))
        await conn.commit()
    return Json_Response(row, 201)


@router.put('/plans/{plan_id}', dependencies=[Depends(Require_Role('operator'))])
async def Update_Plan(request: Request, plan_id: str, body: dict = Body(...)):
    problems = Test_Plan(body.get('steps'))
    if problems:
        raise HTTPException(422, problems)
    async with request.app.state.pool.connection() as conn:
        owner = await (await conn.execute('SELECT created_by_id FROM plans WHERE id = %s', (plan_id,))).fetchone()
        if owner is not None:
            Check_Owner(request.state.principal, owner['created_by_id'])
        await conn.execute('UPDATE schedules SET cloud_confirmed = false WHERE plan_id = %s', (plan_id,))
        row = await (await conn.execute('UPDATE plans SET name = COALESCE(%s, name), steps = %s WHERE id = %s RETURNING *', (body.get('name'), Jsonb(body['steps']), plan_id))).fetchone()
        await conn.commit()
    if row is None:
        raise HTTPException(404, 'plan not found')
    return Json_Response(row)


@router.delete('/plans/{plan_id}', status_code=204, dependencies=[Depends(Require_Role('operator'))])
async def Remove_Plan(request: Request, plan_id: str):
    async with request.app.state.pool.connection() as conn:
        owner = await (await conn.execute('SELECT created_by_id FROM plans WHERE id = %s', (plan_id,))).fetchone()
        if owner is not None:
            Check_Owner(request.state.principal, owner['created_by_id'])
        # Deleting a plan cascades to its schedules, so a scheduled template is only taken off the template list.
        kept = await conn.execute('UPDATE plans SET is_template = false WHERE id = %s AND is_template AND EXISTS (SELECT 1 FROM schedules WHERE plan_id = %s)', (plan_id, plan_id))
        if not kept.rowcount:
            await conn.execute('DELETE FROM plans WHERE id = %s', (plan_id,))
        await conn.commit()


def Job_Gpus(steps, names):
    """The GPUs a job was told to use, by name ('A + B'); different choices in different steps are listed separately. Empty when it chose none."""
    seen = []
    for st in steps or []:
        chosen = (st.get('params') or {}).get('gpus') if isinstance(st, dict) else None
        if chosen:
            label = ' + '.join(names.get(u) or str(u)[:12] for u in chosen)
            if label not in seen:
                seen.append(label)
    return '; '.join(seen)


@router.get('/jobs')
async def Get_Jobs(request: Request, status: str = '', host_id: str = '', limit: int = Query(100, ge=1), offset: int = Query(0, ge=0), paged: bool = False):
    if paged:
        async with request.app.state.pool.connection() as conn:
            return Json_Response(await queries.Get_JobPage(conn, dict(request.query_params), min(limit, 500), offset))
    where, values = ['TRUE'], []
    if status:
        where.append('j.status = ANY(%s)')
        values.append(status.split(','))
    if host_id:
        where.append('j.host_id = %s')
        values.append(host_id)
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            f"""SELECT j.*, h.name AS host, p.name AS plan,
                       (SELECT string_agg(DISTINCT NULLIF(r.engine, ''), ', ') FROM runs r WHERE r.job_id = j.id) AS engines,
                       (SELECT string_agg(DISTINCT COALESCE(NULLIF(r.model, ''), NULLIF(r.family, '')), ', ')
                        FROM runs r WHERE r.job_id = j.id) AS models
                FROM jobs j JOIN hosts h ON h.id = j.host_id LEFT JOIN plans p ON p.id = j.plan_id
                WHERE {' AND '.join(where)} ORDER BY j.queued_at DESC, j.id DESC LIMIT %s OFFSET %s""", values + [min(limit, 500), offset])).fetchall()
        hosts = await (await conn.execute("SELECT id, hardware->'gpus' AS gpus FROM hosts WHERE id = ANY(%s)", ([r['host_id'] for r in rows],))).fetchall()
    names = {h['id']: {g.get('uuid'): g.get('name') for g in h['gpus'] or []} for h in hosts}
    for r in rows:
        r['gpus'] = Job_Gpus(r['steps'], names.get(r['host_id'], {}))
    return Json_Response(rows)


@router.post('/jobs', status_code=201, dependencies=[Depends(Require_Role('operator'))])
async def Add_Job(request: Request, body: dict = Body(...)):
    """Run now: a plan or ad-hoc steps on a host. The scheduler dispatches it as soon as the host is free."""
    async with request.app.state.pool.connection() as conn:
        steps, plan_id = body.get('steps'), body.get('plan_id')
        if plan_id:
            plan = await (await conn.execute('SELECT steps FROM plans WHERE id = %s', (plan_id,))).fetchone()
            if plan is None:
                raise HTTPException(404, 'plan not found')
            steps = plan['steps']
        problems = Test_Plan(steps)
        wanted = {u for st in steps if isinstance(st, dict) for u in (st.get('params') or {}).get('gpus') or []}
        if wanted and not problems:
            host = await (await conn.execute('SELECT hardware FROM hosts WHERE id = %s', (body['host_id'],))).fetchone()
            known = {g.get('uuid') for g in ((host or {}).get('hardware') or {}).get('gpus') or []}
            problems = [f'GPU {u} is not in this host\'s inventory' for u in sorted(wanted - known)]
        if problems:
            raise HTTPException(422, problems)
        steps, estimate = await Validate_CloudQueue(conn, body['host_id'], steps, confirmed=body.get('cloud_confirmed') is True)
        if estimate['cloud'] and body.get('via_ai'):
            raise HTTPException(409, 'queue paid cloud runs from Run tests after reviewing the cost estimate')
        row = await (await conn.execute('INSERT INTO jobs (plan_id, host_id, trigger, steps, created_by_id, cloud_confirmed) VALUES (%s, %s, %s, %s, %s, %s) RETURNING *', (plan_id, body['host_id'], 'manual', Jsonb(steps), Created_By_Id(request.state.principal), estimate['cloud']))).fetchone()
        await Set_NotificationChoice(conn, 'jobs', row['id'], body)
        await Send_Event(conn, 'job.queued', host_id=body['host_id'], payload={'job_id': row['id'], 'by': Created_By_Id(request.state.principal)})
        await Write_Audit(conn, request.state.principal, 'job.queued', str(row['id']), {'host_id': body['host_id'], 'steps': [s.get('test') for s in steps]}, Get_ClientIp(request))
        await conn.commit()
    return Json_Response(row, 201)


@router.post('/jobs/{job_id}/cancel', dependencies=[Depends(Require_Role('operator'))])
async def Cancel_Job(request: Request, job_id: str):
    async with request.app.state.pool.connection() as conn:
        await conn.execute('SELECT id FROM hosts WHERE id = (SELECT host_id FROM jobs WHERE id = %s) FOR NO KEY UPDATE', (job_id,))
        job = await (await conn.execute('SELECT id, host_id, status, created_by_id FROM jobs WHERE id = %s', (job_id,))).fetchone()
        if job is None:
            raise HTTPException(404, 'job not found')
        Check_Owner(request.state.principal, job['created_by_id'])
        if job['status'] == 'queued':
            await conn.execute("UPDATE jobs SET status = 'cancelled', finished_at = now(), reason = 'cancelled before it started' WHERE id = %s", (job_id,))
            await reference.Finish_Reference(conn, job['host_id'], job_id, 'cancelled')
            await Send_Event(conn, 'job.finished', host_id=job['host_id'], payload={'job_id': job_id, 'status': 'cancelled'})
        elif job['status'] == 'running':
            await conn.execute('UPDATE jobs SET cancel_requested = true WHERE id = %s', (job_id,))
            await request.app.state.agents.Send(job['host_id'], {'type': 'job.cancel', 'job_id': job_id})
        else:
            raise HTTPException(409, f"job is already {job['status']}")
        await Write_Audit(conn, request.state.principal, 'job.cancelled', job_id, ip=Get_ClientIp(request))
        await conn.commit()
    return {'ok': True}


@router.delete('/jobs/{job_id}', dependencies=[Depends(Require_Role('operator'))])
async def Delete_Job(request: Request, job_id: str):
    """Remove a finished job from the list. Its runs and results stay (they just lose the link to the job). A queued or running job must be cancelled first."""
    async with request.app.state.pool.connection() as conn:
        job = await (await conn.execute('SELECT id, host_id, status, created_by_id FROM jobs WHERE id = %s', (job_id,))).fetchone()
        if job is None:
            raise HTTPException(404, 'job not found')
        Check_Owner(request.state.principal, job['created_by_id'])
        if job['status'] in ('queued', 'running', 'starting'):
            raise HTTPException(409, f"job is {job['status']}; stop it before deleting it")
        await conn.execute('DELETE FROM jobs WHERE id = %s', (job_id,))
        await Write_Audit(conn, request.state.principal, 'job.deleted', job_id, {'status': job['status']}, Get_ClientIp(request))
        await Send_Event(conn, 'job.deleted', host_id=job['host_id'], payload={'job_id': job_id})
        await conn.commit()
    return {'ok': True}


def Get_NextRun(schedule, after=None):
    after = after or datetime.now(timezone.utc)
    if schedule['kind'] == 'once':
        return schedule['run_at'] if schedule['run_at'] and schedule['run_at'] > after else None
    tz = zoneinfo.ZoneInfo(schedule['tz'])
    return croniter(schedule['cron'], after.astimezone(tz)).get_next(datetime).astimezone(timezone.utc)


@router.get('/schedules')
async def Get_Schedules(request: Request):
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            """SELECT s.*, h.name AS host, p.name AS plan FROM schedules s JOIN hosts h ON h.id = s.host_id JOIN plans p ON p.id = s.plan_id ORDER BY s.next_run_at NULLS LAST""")).fetchall()
    return Json_Response(rows)


@router.post('/schedules', status_code=201, dependencies=[Depends(Require_Role('operator'))])
async def Add_Schedule(request: Request, body: dict = Body(...)):
    kind = body.get('kind')
    if kind not in ('once', 'cron'):
        raise HTTPException(422, "kind must be 'once' or 'cron'")
    schedule = {'kind': kind, 'cron': body.get('cron'), 'tz': body.get('tz') or 'Australia/Perth',
                'run_at': datetime.fromisoformat(body['run_at']) if body.get('run_at') else None}
    try:
        zoneinfo.ZoneInfo(schedule['tz'])
        if kind == 'cron' and not croniter.is_valid(schedule['cron'] or ''):
            raise ValueError('invalid cron expression')
        if kind == 'once' and (schedule['run_at'] is None or schedule['run_at'].tzinfo is None):
            raise ValueError("'once' needs run_at with a time zone offset")
    except Exception as error:
        raise HTTPException(422, str(error))
    nxt = Get_NextRun(schedule)
    async with request.app.state.pool.connection() as conn:
        plan = await (await conn.execute('SELECT steps FROM plans WHERE id = %s', (body['plan_id'],))).fetchone()
        if plan is None:
            raise HTTPException(404, 'plan not found')
        _, estimate = await Validate_CloudQueue(conn, body['host_id'], plan['steps'], confirmed=body.get('cloud_confirmed') is True)
        row = await (await conn.execute(
            """INSERT INTO schedules (plan_id, host_id, kind, cron, tz, run_at, misfire, next_run_at, created_by_id, cloud_confirmed) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
            (body['plan_id'], body['host_id'], kind, schedule['cron'], schedule['tz'], schedule['run_at'], body.get('misfire', 'skip'), nxt, Created_By_Id(request.state.principal), estimate['cloud']))).fetchone()
        await Set_NotificationChoice(conn, 'schedules', row['id'], body)
        await Write_Audit(conn, request.state.principal, 'schedule.created', str(row['id']), {'kind': kind}, Get_ClientIp(request))
        await Send_Event(conn, 'schedule.added', host_id=body['host_id'], payload={'schedule_id': row['id'], 'next_run_at': nxt})
        await conn.commit()
    return Json_Response(row, 201)


@router.patch('/schedules/{schedule_id}', dependencies=[Depends(Require_Role('operator'))])
async def Update_Schedule(request: Request, schedule_id: str, body: dict = Body(...)):
    async with request.app.state.pool.connection() as conn:
        owner = await (await conn.execute('SELECT s.created_by_id, s.host_id, s.cloud_confirmed, p.steps FROM schedules s JOIN plans p ON p.id = s.plan_id WHERE s.id = %s', (schedule_id,))).fetchone()
        if owner and body.get('enabled'):
            await Validate_CloudQueue(conn, owner['host_id'], owner['steps'], confirmed=owner['cloud_confirmed'] or body.get('cloud_confirmed') is True)
        if owner is not None:
            Check_Owner(request.state.principal, owner['created_by_id'])
        row = await (await conn.execute('UPDATE schedules SET enabled = %s, cloud_confirmed = cloud_confirmed OR %s WHERE id = %s RETURNING *', (bool(body.get('enabled')), body.get('cloud_confirmed') is True, schedule_id))).fetchone()
        await conn.commit()
    if row is None:
        raise HTTPException(404, 'schedule not found')
    return Json_Response(row)


@router.delete('/schedules/{schedule_id}', status_code=204, dependencies=[Depends(Require_Role('operator'))])
async def Remove_Schedule(request: Request, schedule_id: str):
    async with request.app.state.pool.connection() as conn:
        owner = await (await conn.execute('SELECT created_by_id FROM schedules WHERE id = %s', (schedule_id,))).fetchone()
        if owner is not None:
            Check_Owner(request.state.principal, owner['created_by_id'])
        await conn.execute('DELETE FROM schedules WHERE id = %s', (schedule_id,))
        await conn.commit()


# ---- AI actions ------------------------------------------------------------------------------------------------------------------------------

@router.post('/ai/actions/{action_id}/confirm', status_code=200)
async def Confirm_AiAction(request: Request, action_id: str):
    principal = request.state.principal
    
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute(
            """SELECT id, user_id, tool, arguments, risk FROM ai_actions WHERE id = %s AND status = 'pending' AND expires_at > now()""",
            (action_id,))).fetchone()
        
        if not row:
            raise HTTPException(404, 'action not found or expired')
        
        if principal.user_id is not None and row['user_id'] != principal.user_id:   # only the person the assistant acted for may confirm, whatever their role (no user exists with authentication off)
            raise HTTPException(403, 'not authorized to confirm this action')
        
        from .ai_chat import Execute_Action
        result = await Execute_Action(conn, principal, action_id, request.app.state)
        
        await Write_Audit(conn, principal, 'ai_action.confirmed', action_id, {
            'tool': row['tool'],
            'arguments': dict(row['arguments'])
        }, ip=Get_ClientIp(request))
        await conn.commit()
    
    return Json_Response(result)


@router.post('/ai/actions/{action_id}/cancel', status_code=200)
async def Cancel_AiAction(request: Request, action_id: str):
    principal = request.state.principal
    
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute(
            """SELECT id, user_id, tool, arguments FROM ai_actions WHERE id = %s AND status = 'pending' AND expires_at > now()""",
            (action_id,))).fetchone()
        
        if not row:
            raise HTTPException(404, 'action not found or expired')
        
        if principal.user_id is not None and row['user_id'] != principal.user_id:   # only the person the assistant acted for may cancel, whatever their role (no user exists with authentication off)
            raise HTTPException(403, 'not authorized to cancel this action')
        
        await conn.execute(
            """UPDATE ai_actions SET status = 'cancelled', expires_at = now() WHERE id = %s""",
            (action_id,))
        
        await Write_Audit(conn, principal, 'ai_action.cancelled', action_id, {
            'tool': row['tool'],
            'arguments': dict(row['arguments'])
        }, ip=Get_ClientIp(request))
        await conn.commit()
    
    return {'ok': True}


@router.get('/dashboards/cloud-cost')
async def Get_CloudCosts(request: Request):
    where, values = queries.Build_RunFilter(dict(request.query_params))
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            f"""SELECT id, family, model, gpu_mode, summary, status,
                CASE WHEN status = 'complete' AND coalesce(summary#>>'{{validity,status}}', 'complete') = 'complete'
                  THEN (SELECT CASE WHEN count(*) = 1 THEN max(percent) END FROM quality_scores q WHERE q.run_id = runs.id)
                END AS quality
                FROM runs WHERE {where} AND gpu_mode = 'cloud' ORDER BY started_at DESC NULLS LAST LIMIT 200""",
            values)).fetchall()
    for run in rows:
        queries.Hide_UnfinishedMetrics(run)
    return Json_Response(rows)


@router.post('/cloud-estimate', dependencies=[Depends(Require_Role('operator'))])
async def Estimate_CloudRun(request: Request, body: dict = Body(...)):
    problems = Test_Plan(body.get('steps'))
    if problems:
        raise HTTPException(422, problems)
    async with request.app.state.pool.connection() as conn:
        _, estimate = await Validate_CloudQueue(conn, body['host_id'], body['steps'])
    return estimate


@router.get('/jobs/{job_id}/estimate', dependencies=[Depends(Require_Role('operator'))])
async def Estimate_CloudJob(request: Request, job_id: str):
    async with request.app.state.pool.connection() as conn:
        job = await (await conn.execute('SELECT host_id, steps FROM jobs WHERE id = %s', (job_id,))).fetchone()
        if job is None:
            raise HTTPException(404, 'job not found')
        _, estimate = await Validate_CloudQueue(conn, job['host_id'], job['steps'])
    return estimate
