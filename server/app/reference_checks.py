"""Per-host reference jobs and the ranking hold they control."""
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from .compare import Compare_Paired, Get_Answers
from .events import Send_Event
from .testcatalog import QUALITY_SETS


async def Get_ReferenceHost(conn, host_id, lock=False):
    sql = 'SELECT reference, reference_state, hardware FROM hosts WHERE id = %s'
    return await (await conn.execute(sql + (' FOR NO KEY UPDATE' if lock else ''), (host_id,))).fetchone()


def Test_ReferenceHold(host):
    return (host['reference_state'] or {}).get('status') in ('checking', 'held')


def Get_ReferenceEngines(hardware):
    engines = (hardware.get('agent') or {}).get('engines') or []
    return {e['name']: e.get('engine_version') or None for e in engines
            if isinstance(e, dict) and isinstance(e.get('name'), str) and e['name'] and e.get('configured') is not False}


def Validate_Reference(body, hardware):
    if body is None:
        return None
    if not isinstance(body, dict):
        raise HTTPException(422, 'reference must be an object or null')
    engine, sets, size = body.get('engine'), body.get('sets'), body.get('size')
    if not isinstance(engine, str) or engine not in Get_ReferenceEngines(hardware):
        raise HTTPException(422, 'choose a configured engine profile on this host')
    if not isinstance(sets, list) or not sets or any(s not in QUALITY_SETS for s in sets) or len(set(sets)) != len(sets):
        raise HTTPException(422, 'choose one or more distinct quality sets')
    if type(size) is not int or not 1 <= size <= 500:
        raise HTTPException(422, 'size must be a whole number from 1 to 500')
    return {'engine': engine, 'sets': sets, 'size': size}


async def Set_ReferenceState(conn, host_id, state):
    await conn.execute('UPDATE hosts SET reference_state = %s WHERE id = %s', (Jsonb(state) if state else None, host_id))
    await Send_Event(conn, 'host.updated', host_id=host_id, payload={'reference_state': state})
    return state


async def Stop_QueuedReference(conn, host_id, job_id):
    if job_id:
        row = await (await conn.execute(
            """UPDATE jobs SET status = 'cancelled', finished_at = now(), reason = 'reference configuration or version changed'
               WHERE id = %s AND status = 'queued' RETURNING id""", (job_id,))).fetchone()
        if row:
            await Send_Event(conn, 'job.finished', host_id=host_id, payload={'job_id': job_id, 'status': 'cancelled'})


async def Queue_Reference(conn, host_id, host, *, force=False, created_by=None):
    config, state = host['reference'], host['reference_state'] or {}
    if not config:
        return host['reference_state']
    hardware = host['hardware'] or {}
    engines = Get_ReferenceEngines(hardware)
    engine = config['engine']
    versions = {'agent_version': (hardware.get('agent') or {}).get('version'), 'engine_version': engines.get(engine)}
    same_versions = all(state.get(k) == v for k, v in versions.items())
    if not force and state and same_versions and bool(state.get('job_id')) == (engine in engines):
        return state
    await Stop_QueuedReference(conn, host_id, state.get('job_id'))
    state = {**state, **versions, 'status': 'checking', 'job_id': None, 'reason': None}
    if engine not in engines:
        return await Complete_Reference(conn, host_id, state, f'reference engine profile {engine} is no longer reported')
    steps = [{'test': f'quality.{s}', 'params': {'engine': engine, 'size': config['size']}} for s in config['sets']]
    job = await (await conn.execute(
        """INSERT INTO jobs (host_id, trigger, steps, created_by_id) VALUES (%s, 'reference', %s, %s) RETURNING id""",
        (host_id, Jsonb(steps), created_by))).fetchone()
    state['job_id'] = str(job['id'])
    await Send_Event(conn, 'job.queued', host_id=host_id, payload={'job_id': job['id'], 'trigger': 'reference'})
    return await Set_ReferenceState(conn, host_id, state)


async def Complete_Reference(conn, host_id, state, reason=None):
    checked_at = (await (await conn.execute('SELECT now() AS checked_at')).fetchone())['checked_at']
    state = {**state, 'status': 'held' if reason else 'passed', 'reason': reason, 'checked_at': checked_at.isoformat()}
    if not reason:
        await conn.execute('UPDATE runs SET held = false WHERE host_id = %s AND held', (host_id,))
    return await Set_ReferenceState(conn, host_id, state)


async def Check_ReferenceRuns(conn, host_id, host, *, accept=False):
    config, state = host['reference'], host['reference_state']
    rows = await (await conn.execute(
        """SELECT DISTINCT ON (settings->>'set') id, settings->>'set' AS set_name, status, legacy,
                  summary->>'method_id' AS method
           FROM runs WHERE host_id = %s AND job_id = %s AND kind = 'quality'
           ORDER BY settings->>'set', started_at DESC, id DESC""", (host_id, state['job_id']))).fetchall()
    runs = {r['set_name']: r for r in rows}
    baseline = dict(state.get('baseline') or {})
    reason = None
    for name in config['sets']:
        run = runs.get(name)
        if not run or run['status'] != 'complete' or run['legacy'] or not run['method']:
            reason = reason or f"{name}: {run['status'] if run and run['status'] != 'complete' else 'no valid reference result'}"
            continue
        answers = await Get_Answers(conn, run['id'])
        if not answers:
            reason = reason or f'{name}: no answered questions'
            continue
        previous = None
        if not accept and name in baseline:
            previous = await (await conn.execute(
                "SELECT id FROM runs WHERE id = %s AND host_id = %s AND summary->>'method_id' = %s",
                (baseline[name], host_id, run['method']))).fetchone()
        if not previous:
            baseline[name] = str(run['id'])
        else:
            paired = Compare_Paired(answers, await Get_Answers(conn, previous['id']))
            agreement = paired['both_right'] + paired['both_wrong']
            if paired['verdict'] not in ('equivalent', 'too close to call') or 10 * agreement < 9 * paired['questions']:
                reason = reason or f"{name}: {paired['verdict']} ({agreement} of {paired['questions']} shared outcomes matched)"
    return {**state, 'baseline': baseline}, reason


async def Finish_Reference(conn, host_id, job_id, status, reason=None, *, host=None):
    host = host or await Get_ReferenceHost(conn, host_id, lock=True)
    state = host['reference_state'] or {}
    interrupted = state.get('status') == 'held' and state.get('reason') == 'reference job interrupted'
    if not host['reference'] or state.get('job_id') != str(job_id) or (state.get('status') != 'checking' and not interrupted):
        return
    if status == 'done':
        state, reason = await Check_ReferenceRuns(conn, host_id, host)
    else:
        reason = f'reference job {status}' + (f': {reason}' if reason else '')
    await Complete_Reference(conn, host_id, state, reason)
