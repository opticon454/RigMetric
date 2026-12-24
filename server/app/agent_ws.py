"""Agent connection: one WebSocket per host, outbound from the agent, so GPU machines need no open inbound port.

Agent to server messages: hello, heartbeat, telemetry, run.start, run.samples, run.finish, job.progress, job.finish.
Agents that request result acknowledgements replay their outbox before sending results.ready.
Server to agent messages include welcome, result.ack, run.created for earlier agents, job.start and job.cancel.
"""
import asyncio
import datetime
import logging

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from psycopg import DataError, IntegrityError
from psycopg.types.json import Jsonb

from .agent_update import Record_Result
from .auth import Get_TokenHash
from .discovery_settings import Push_Discovery
from .engine_keys import Get_DeliveryKeys, Get_Keys, Push_Keys
from .cloud_providers import Push_Providers
from .cloud_budgets import Enforce_RunningBudgets, Get_BudgetReason, Reserve_Request, Stop_Job
from .cloud_runs import Get_JobEngine, Get_RunCost, Record_Usage, Update_RunCost
from .events import Dump_Json, Send_Event
from .reference_checks import Finish_Reference, Get_ReferenceHost, Queue_Reference, Test_ReferenceHold
from .stats import Get_RunStats
from .telemetry import Test_LiveThrottle
from .testcatalog import BY_ID

log = logging.getLogger('rigmetric.agent')
router = APIRouter()
MAX_ATTEMPTS = 3
RESULT_TYPES = {'run.start', 'run.samples', 'run.finish', 'job.progress', 'job.finish', 'cloud.usage', 'agent.update.result'}
SAMPLE_COLUMNS = ['ttft_ms', 'ttst_ms', 'itl_ms', 'latency_ms', 'prefill_tps', 'decode_tps', 'prompt_tokens', 'output_tokens']


class AgentRegistry:
    def __init__(self):
        self.connections = {}
        self.connecting = set()
        self.welcomed = set()

    def Is_Connected(self, host_id):
        return str(host_id) in self.connections

    def Is_Online(self, host_id):
        return self.Is_Connected(host_id) and str(host_id) not in self.connecting

    async def Send(self, host_id, message):
        host_id = str(host_id)
        if host_id in self.connecting and host_id not in self.welcomed:
            return False
        socket = self.connections.get(host_id)
        if socket is None:
            return False
        try:
            await socket.send_json(message)
            return True
        except Exception:
            return False


def Get_Time(value):
    if value is None:
        return datetime.datetime.now(datetime.timezone.utc)
    return datetime.datetime.fromtimestamp(float(value), datetime.timezone.utc)


async def Mark_Interrupted(conn, host_id, active_job_id=None):
    """Mark work the agent no longer holds and queue its unfinished steps."""
    reference = await Get_ReferenceHost(conn, host_id, lock=True)
    if reference is None:
        return
    held = Test_ReferenceHold(reference)
    rows = await (await conn.execute("SELECT id, steps, progress, attempts, plan_id, schedule_id, created_by_id, trigger, cancel_requested FROM jobs WHERE host_id = %s AND status = 'running'", (host_id,))).fetchall()
    for job in rows:
        if str(job['id']) == str(active_job_id):
            continue
        cancelled = job['cancel_requested']
        status = 'cancelled' if cancelled else 'interrupted'
        reason = 'cancelled before the agent acknowledged' if cancelled else 'host restarted or disconnected during the run'
        await conn.execute("UPDATE jobs SET status = %s, finished_at = now(), reason = %s WHERE id = %s", (status, reason, job['id']))
        await conn.execute('UPDATE cloud_spend SET active = false WHERE job_id = %s', (job['id'],))
        await conn.execute("UPDATE runs SET status = %s, finished_at = now(), held = held OR %s WHERE job_id = %s AND status = 'running'", (status, held, job['id']))
        if cancelled:
            await Send_Event(conn, 'job.finished', host_id=host_id, payload={'job_id': job['id'], 'status': status, 'reason': reason})
        else:
            await Send_Event(conn, 'job.interrupted', host_id=host_id, payload={'job_id': job['id']})
        if job['trigger'] == 'reference':
            await Finish_Reference(conn, host_id, job['id'], status, host=reference)
            continue
        if cancelled:
            continue
        done = int((job['progress'] or {}).get('step_index', 0))
        remaining = job['steps'][done:]
        cloud_job = any((s.get('params') or {}).get('_cloud') for s in job['steps'])
        if remaining and not cloud_job and job['attempts'] < MAX_ATTEMPTS:
            new = await (await conn.execute(
                "INSERT INTO jobs (plan_id, host_id, schedule_id, trigger, steps, attempts, reason, created_by_id, resume_of) VALUES (%s, %s, %s, 'resume', %s, %s, %s, %s, %s) RETURNING id",
                (job['plan_id'], host_id, job['schedule_id'], Jsonb(remaining), job['attempts'] + 1, f"resuming at step {done + 1} after an interruption", job['created_by_id'], job['id']))).fetchone()
            await Send_Event(conn, 'job.queued', host_id=host_id, payload={'job_id': new['id'], 'resume_of': job['id']})


async def Skip_Resume(conn, host_id, job_id):
    """The original job is still alive (or finished offline): a resume that has not started would run its steps twice."""
    rows = await (await conn.execute("UPDATE jobs SET status = 'skipped', finished_at = now(), reason = 'the original job recovered' WHERE resume_of = %s AND host_id = %s AND status = 'queued' RETURNING id",
                                     (job_id, host_id))).fetchall()
    for row in rows:
        await Send_Event(conn, 'job.finished', host_id=host_id, payload={'job_id': row['id'], 'status': 'skipped', 'reason': 'the original job recovered'})


async def Restore_ActiveJob(conn, host_id, active_job_id):
    if not active_job_id:
        return
    row = await (await conn.execute(
        "UPDATE jobs SET status = 'running', finished_at = NULL, reason = NULL WHERE host_id = %s AND id::text = %s AND status = 'interrupted' RETURNING id",
        (host_id, str(active_job_id)))).fetchone()
    if row:
        await conn.execute("UPDATE runs SET status = 'running', finished_at = NULL WHERE job_id = %s AND status = 'interrupted'", (row['id'],))
        await Skip_Resume(conn, host_id, row['id'])
        await Send_Event(conn, 'job.started', host_id=host_id, payload={'job_id': row['id'], 'restored': True})


def Is_LegacyRun(kind, settings):
    """A run from an agent older than the generated tests and the fixed-length speed test is archived at once, never ranked."""
    test = settings.get('test')
    if test not in BY_ID:
        return True
    if kind == 'quality':
        return 'template_check' not in settings
    if kind == 'speed':
        return 'fixed_length' not in settings
    return False


async def Handle_Message(app, host, message, delivery_id=None):
    pool, kind = app.state.pool, message.get('type')
    host_id = host['id']
    reply = None
    async with pool.connection() as conn:
        if delivery_id:
            # The receipt and its result must commit together, including when the acknowledgement is lost.
            received = await (await conn.execute(
                'INSERT INTO agent_deliveries (host_id, id) VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING id',
                (host_id, delivery_id))).fetchone()
            if received is None:
                return
        if kind in ('run.samples', 'run.finish') or (kind == 'telemetry' and message.get('run_id')):
            sql = 'SELECT id FROM runs WHERE id = %s AND host_id = %s'
            if kind == 'run.samples':
                sql += ' FOR NO KEY UPDATE'   # serialise sample IDs across reconnects
            owned = await (await conn.execute(sql, (message['run_id'], host_id))).fetchone()
            if not owned:
                raise ValueError('run does not belong to this host')
        if kind in ('job.progress', 'job.finish') or (kind == 'run.start' and message.get('job_id')):
            job = await (await conn.execute('SELECT trigger FROM jobs WHERE id = %s AND host_id = %s', (message['job_id'], host_id))).fetchone()
            if not job:
                raise ValueError('job does not belong to this host')
        if kind == 'heartbeat':
            await conn.execute("UPDATE hosts SET last_seen = now(), status = 'online' WHERE id = %s", (host_id,))
        elif kind == 'inventory':
            await Update_Inventory(conn, host, message)
            await Send_Event(conn, 'host.updated', host_id=host_id, payload={'host': host['name']})
        elif kind == 'telemetry':
            rows = [(Get_Time(s.get('ts')), host_id, message.get('run_id'), s['device'], s['metric'], s.get('value')) for s in message.get('samples', [])]
            async with conn.cursor() as cur:
                await cur.executemany('INSERT INTO telemetry (ts, host_id, run_id, device, metric, value) VALUES (%s, %s, %s, %s, %s, %s)', rows)
            latest = {f"{s['device']}.{s['metric']}": s.get('value') for s in message.get('samples', [])}
            throttled = await Test_LiveThrottle(conn, message.get('run_id'), message.get('samples', []))
            await Send_Event(conn, 'telemetry', host_id=host_id, run_id=message.get('run_id'), payload={'host': host['name'], 'latest': latest, 'throttled': throttled})
            await conn.execute('UPDATE hosts SET last_seen = now() WHERE id = %s', (host_id,))
        elif kind == 'cloud.request':
            try:
                grant = await Reserve_Request(conn, host_id, message)
            except HTTPException as error:
                grant = {'allowed': False, 'reason': str(error.detail)}
            if grant.get('budget'):
                job = await (await conn.execute('SELECT * FROM jobs WHERE id = %s AND host_id = %s', (message['job_id'], host_id))).fetchone()
                if job:
                    await Stop_Job(app, conn, job, grant['reason'])
            await conn.commit()
            await app.state.agents.Send(host_id, {'type': 'cloud.grant', 'request_id': message['request_id'], **grant})
        elif kind == 'cloud.usage':
            await Record_Usage(conn, host_id, message)
            await Enforce_RunningBudgets(app, conn)
        elif kind == 'run.start':
            r = message['run']
            if message.get('job_id') and job['trigger'] == 'reference':
                r['settings'] = {**(r.get('settings') or {}), 'smoke': True}
            cloud = (r.get('settings') or {}).get('cloud')
            if cloud:
                _, canonical = await Get_JobEngine(conn, host_id, message.get('job_id'), cloud.get('step_index'))
                r['settings']['cloud'] = canonical
                r['gpu_mode'], r['hardware'] = 'cloud', {}
                r['engine'], r['family'], r['model'] = canonical['engine'], canonical['family'], canonical['model']
            row = await (await conn.execute(
                """INSERT INTO runs (id, host_id, host_name, job_id, kind, status, source, engine, engine_version, family, model, quantisation, gpu_mode, context,
                                     tags, started_at, settings, hardware, legacy)
                   VALUES (COALESCE(%s::uuid, gen_random_uuid()), %s, %s, %s, %s, 'running', 'live', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING RETURNING id""",
                (message.get('run_id'), host_id, host['name'], message.get('job_id'), r.get('kind', 'speed'), r.get('engine'), r.get('engine_version'), r.get('family'), r.get('model'),
                 r.get('quantisation'), r.get('gpu_mode'), r.get('context'), r.get('tags') or [], Get_Time(message.get('ts')), Jsonb(r.get('settings') or {}), Jsonb(r.get('hardware') or {}),
                 Is_LegacyRun(r.get('kind', 'speed'), r.get('settings') or {})))).fetchone()
            if row:
                if cloud:
                    await conn.execute('UPDATE cloud_spend SET run_id = %s WHERE job_id = %s AND host_id = %s AND step_index = %s AND run_id IS NULL',
                                       (row['id'], message.get('job_id'), host_id, cloud['step_index']))
                    await Update_RunCost(conn, row['id'])
                await Send_Event(conn, 'run.started', host_id=host_id, run_id=row['id'], payload={'host': host['name'], 'kind': r.get('kind'), 'family': r.get('family'), 'quantisation': r.get('quantisation')})
            else:
                row = await (await conn.execute('SELECT id FROM runs WHERE id = %s AND host_id = %s AND job_id IS NOT DISTINCT FROM %s',
                                               (message['run_id'], host_id, message.get('job_id')))).fetchone()
                if row is None:
                    raise ValueError('run does not belong to this host and job')
            if not delivery_id:
                reply = {'type': 'run.created', 'ref': message.get('ref'), 'run_id': str(row['id'])}
        elif kind == 'run.samples':
            run_id = message['run_id']
            inserted = False
            for s in message.get('samples', []):
                extra = s.get('extra') or {}
                if extra.get('request_id'):
                    spend = await (await conn.execute('SELECT cost_usd FROM cloud_spend WHERE request_id = %s AND host_id = %s AND run_id = %s', (extra['request_id'], host_id, run_id))).fetchone()
                    if spend:
                        extra['cost_usd'] = str(spend['cost_usd']) if spend['cost_usd'] is not None else None
                row = await conn.execute(
                    """INSERT INTO samples (run_id, seq, phase, ok, error, prompt_tokens, output_tokens, ttft_ms, ttst_ms, itl_ms, latency_ms, prefill_tps, decode_tps, extra)
                       SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                       WHERE NOT %s OR NOT EXISTS (SELECT 1 FROM samples WHERE run_id = %s AND seq = %s AND phase = %s)""",
                    (run_id, s.get('seq', 0), s.get('phase', 'measured'), s.get('ok', True), s.get('error'), s.get('prompt_tokens'), s.get('output_tokens'),
                     s.get('ttft_ms'), s.get('ttst_ms'), s.get('itl_ms'), s.get('latency_ms'), s.get('prefill_tps'), s.get('decode_tps'), Jsonb(extra),
                     'seq' in s, run_id, s.get('seq', 0), s.get('phase', 'measured')))
                inserted |= row.rowcount > 0
            if inserted:
                count = (await (await conn.execute('SELECT count(*) AS n FROM samples WHERE run_id = %s', (run_id,))).fetchone())['n']
                last = message['samples'][-1]
                await Send_Event(conn, 'run.progress', host_id=host_id, run_id=run_id, payload={'samples': count, 'last': {k: last.get(k) for k in SAMPLE_COLUMNS}})
        elif kind == 'run.finish':
            run_id = message['run_id']
            reference = await Get_ReferenceHost(conn, host_id, lock=True)
            held = Test_ReferenceHold(reference)
            existing = await (await conn.execute('SELECT kind, gpu_mode, status FROM runs WHERE id = %s AND host_id = %s', (run_id, host_id))).fetchone()
            if existing and existing['status'] == 'stopped by budget':
                message['status'] = 'stopped by budget'
            interrupted_quality = existing and existing['kind'] == 'quality' and message.get('status') in ('interrupted', 'cancelled')
            rows = await (await conn.execute('SELECT * FROM samples WHERE run_id = %s', (run_id,))).fetchall()
            reported = dict(message.get('summary') or {})
            if interrupted_quality and 'requested_total' not in reported:
                # Older agents counted unasked questions. Retained samples are the evidence for their progress.
                measured = [row for row in rows if row['phase'] == 'measured']
                if 'total' in reported:
                    reported['requested_total'] = reported['total']
                reported.update(total=len(measured), answered=sum(row['ok'] for row in measured))
            if interrupted_quality:
                reported.pop('metrics', None)
            for q in message.get('scores', []):
                extra = dict(q.get('extra') or {})
                if interrupted_quality:
                    extra.pop('metrics', None)
                    extra.pop('ci95', None)
                    extra.update({key: reported[key] for key in ('total', 'answered', 'requested_total') if key in reported})
                await conn.execute('INSERT INTO quality_scores (run_id, set_name, correct, total, percent, extra) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (run_id, set_name) DO UPDATE SET correct = EXCLUDED.correct, total = EXCLUDED.total, percent = EXCLUDED.percent, extra = EXCLUDED.extra',
                                   (run_id, q['set_name'], q['correct'], reported['total'] if interrupted_quality else q['total'],
                                    None if interrupted_quality else q['percent'], Jsonb(extra)))
            stats = Get_RunStats(rows)
            pick = lambda key: (stats[key] or {}).get('p50')
            medians = {k: v for k, v in {'decode_tokens_per_second': pick('decode_tps'), 'prefill_tokens_per_second': pick('prefill_tps'),
                                         'request_seconds': (pick('latency_ms') / 1000) if pick('latency_ms') is not None else None}.items() if v is not None}
            prompt = pick('prompt_tokens')
            summary = {'medians': medians, 'stats': stats, **reported}
            if existing and existing['gpu_mode'] == 'cloud':
                summary['cost'] = await Get_RunCost(conn, run_id)
            await conn.execute("UPDATE runs SET status = %s, finished_at = %s, summary = %s, held = held OR (status <> 'complete' AND %s), prompt_tokens = COALESCE(%s, prompt_tokens) WHERE id = %s",
                               (message.get('status', 'complete'), Get_Time(message.get('ts')), Jsonb(summary, dumps=Dump_Json), held, int(prompt) if prompt is not None else None, run_id))
            await Send_Event(conn, 'run.finished', host_id=host_id, run_id=run_id, payload={'host': host['name'], 'status': message.get('status', 'complete'), 'medians': medians})
        elif kind == 'agent.update.result':
            await Record_Result(conn, host, message)
        elif kind == 'job.progress':
            await conn.execute('UPDATE jobs SET progress = %s WHERE id = %s', (Jsonb(message.get('progress') or {}), message['job_id']))
            await Send_Event(conn, 'job.progress', host_id=host_id, payload={'job_id': message['job_id'], 'progress': message.get('progress')})
        elif kind == 'job.finish':
            reference = await Get_ReferenceHost(conn, host_id, lock=True)
            status = message.get('status', 'done')
            existing = await (await conn.execute('SELECT status, reason, cancel_requested FROM jobs WHERE id = %s', (message['job_id'],))).fetchone()
            if existing and existing['status'] == 'cancelled' and existing['cancel_requested']:
                return
            if existing and existing['status'] == 'failed' and existing['reason']:
                status, message['reason'] = 'failed', existing['reason']
            if existing and existing['status'] == 'interrupted':
                await Skip_Resume(conn, host_id, message['job_id'])
            message['reason'] = await Get_BudgetReason(conn, message['job_id'], message.get('reason'))
            await conn.execute('UPDATE jobs SET status = %s, finished_at = %s, reason = %s WHERE id = %s', (status, Get_Time(message.get('ts')), message.get('reason'), message['job_id']))
            await conn.execute('UPDATE cloud_spend SET active = false WHERE job_id = %s', (message['job_id'],))
            if status in ('cancelled', 'failed'):   # the agent can stop without finishing the run it was in the middle of; finished runs keep their results
                await conn.execute("UPDATE runs SET status = %s, finished_at = now(), held = held OR %s WHERE job_id = %s AND status = 'running'",
                                   (status, Test_ReferenceHold(reference), message['job_id']))
            await Finish_Reference(conn, host_id, message['job_id'], status, message.get('reason'), host=reference)
            await Send_Event(conn, 'job.finished', host_id=host_id, payload={'job_id': message['job_id'], 'status': status, 'reason': message.get('reason')})
        await conn.commit()
    if reply:
        await app.state.agents.Send(host_id, reply)
    if kind == 'inventory' and not message.get('cloud') and not (host.get('profile') or {}).get('cloud') and Get_Keys(host_id):
        await Push_Keys(app, host_id)


async def Update_Inventory(conn, host, message):
    """Store what an agent reports about its machine and engines: in its hello, and again when it looks again (for example after it is given engine keys)."""
    hardware = {**(message.get('hardware') or {}), 'agent': {'version': message.get('agent_version'), 'sha256': message.get('agent_sha256'), 'capabilities': message.get('capabilities', []),
                                                             'engines': message.get('engines', [])}}
    if message.get('cloud') is True and 'cloud' in message.get('capabilities', []):
        await conn.execute("UPDATE hosts SET profile = profile || '{\"cloud\":true}'::jsonb WHERE id = %s", (host['id'],))
    await conn.execute("UPDATE hosts SET os = %s, arch = %s, hardware = %s, status = 'online', last_seen = now() WHERE id = %s",
                       (message.get('os'), message.get('arch'), Jsonb(hardware), host['id']))
    reference = await Get_ReferenceHost(conn, host['id'])
    if reference['reference']:
        await Queue_Reference(conn, host['id'], reference)


async def Handle_Hello(app, host, message):
    async with app.state.pool.connection() as conn:
        await Update_Inventory(conn, host, message)
        closed = await (await conn.execute('UPDATE outages SET ended_at = now() WHERE host_id = %s AND ended_at IS NULL RETURNING id', (host['id'],))).fetchone()
        active_job_id = message.get('active_job_id')
        if message.get('result_ack') is not True:
            await Mark_Interrupted(conn, host['id'], active_job_id)
        await Restore_ActiveJob(conn, host['id'], active_job_id)
        await conn.commit()
    return {'host': host['name'], 'recovered_outage': closed['id'] if closed else None}


async def Agent_Ready(app, host, active_job_id, online_payload, replayed=False):
    hid = str(host['id'])
    async with app.state.pool.connection() as conn:
        if replayed:
            await Mark_Interrupted(conn, host['id'], active_job_id)
        if active_job_id and await (await conn.execute(
            "SELECT 1 FROM jobs WHERE host_id = %s AND id::text = %s AND status IN ('running', 'cancelled') AND cancel_requested",
            (host['id'], str(active_job_id)),
        )).fetchone():
            await app.state.agents.Send(hid, {'type': 'job.cancel', 'job_id': str(active_job_id)})
        await Send_Event(conn, 'host.online', host_id=host['id'], payload=online_payload)
        await conn.commit()


@router.websocket('/ws/agent')
async def Connect_Agent(socket: WebSocket):
    app = socket.app
    header = socket.headers.get('authorization', '')
    token = header[7:] if header.lower().startswith('bearer ') else socket.query_params.get('token', '')
    async with app.state.pool.connection() as conn:
        host = await (await conn.execute('SELECT id, name FROM hosts WHERE token_hash = %s', (Get_TokenHash(token),))).fetchone() if token else None
    if host is None:
        await socket.close(code=4401)
        return
    await socket.accept()
    hid = str(host['id'])
    old = app.state.agents.connections.get(hid)
    app.state.agents.connecting.add(hid)
    app.state.agents.welcomed.discard(hid)
    app.state.agents.connections[hid] = socket
    if old is not None:
        try:
            await old.close(code=4409)   # a second agent with the same token replaces the first
        except Exception:
            pass
    try:
        first = await asyncio.wait_for(socket.receive_json(), 30)
        if first.get('type') != 'hello':
            await socket.close(code=4400)
            return
        online_payload = await Handle_Hello(app, host, first)
        acknowledges = first.get('result_ack') is True
        await socket.send_json({'type': 'welcome', 'host_id': hid, 'name': host['name'], 'result_ack': acknowledges})
        app.state.agents.welcomed.add(hid)
        if first.get('cloud') is True:
            await Push_Providers(app)
        else:
            keys = await Get_DeliveryKeys(app, hid)
            if keys:
                await socket.send_json({'type': 'engine.keys', 'keys': keys})   # the agent keeps them in memory only
            async with app.state.pool.connection() as conn:
                await Push_Discovery(app, conn, hid)
        if not acknowledges:
            app.state.agents.connecting.discard(hid)
            await Agent_Ready(app, host, first.get('active_job_id'), online_payload)
        while app.state.agents.connections.get(hid) is socket:
            message = await socket.receive_json()
            kind = message.get('type')
            if acknowledges and kind == 'results.ready' and hid in app.state.agents.connecting:
                await Agent_Ready(app, host, message.get('active_job_id'), online_payload, replayed=True)
                if app.state.agents.connections.get(hid) is socket:
                    app.state.agents.connecting.discard(hid)
                continue
            delivery_id = message.get('delivery_id') if acknowledges and kind in RESULT_TYPES else None
            if delivery_id is not None and (not isinstance(delivery_id, str) or not 1 <= len(delivery_id) <= 64):
                await socket.close(code=4400)
                return
            try:
                await Handle_Message(app, host, message, delivery_id)
            except Exception as error:
                log.exception('agent message failed')
                if delivery_id:
                    if isinstance(error, (DataError, IntegrityError, KeyError, ValueError)) or isinstance(error, HTTPException) and error.status_code < 500:
                        await socket.send_json({'type': 'result.ack', 'delivery_id': delivery_id, 'error': str(error)})
                        continue
                    await socket.close(code=1011)   # the agent keeps the result and retries
                    return
                await socket.send_json({'type': 'error', 'for': kind, 'message': str(error)})
            else:
                if delivery_id:
                    await socket.send_json({'type': 'result.ack', 'delivery_id': delivery_id})
    except (WebSocketDisconnect, asyncio.TimeoutError):
        pass
    finally:
        if app.state.agents.connections.get(hid) is socket:
            del app.state.agents.connections[hid]
            app.state.agents.connecting.discard(hid)
            app.state.agents.welcomed.discard(hid)
            async with app.state.pool.connection() as conn:
                await conn.execute("UPDATE hosts SET status = 'offline' WHERE id = %s", (host['id'],))
                await Send_Event(conn, 'host.offline', host_id=host['id'], payload={'host': host['name']})
                # The job is not interrupted here. An agent that restarts or loses its connection may still be carrying it out (its test tool outlives
                # it), and says so in its next hello. A host that does not come back is handled by the watchdog after RIGMETRIC_JOB_GRACE_SECONDS.
                await conn.commit()
