"""Turns schedules into jobs and hands queued jobs to connected agents, one per host at a time.

A job that cannot start (host busy, offline or in maintenance) stays queued with the reason written on it, so the UI can say why.
A schedule whose time passed while the server was down is recorded as `missed` (or run late, if the schedule says so), never dropped.
"""
import asyncio
import logging
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from .agent_update import Push_Updates
from .api import Get_NextRun
from .events import Send_Event
from .cloud_runs import Validate_CloudQueue
from .cloud_budgets import Check_DispatchBudget, Enforce_RunningBudgets
from fastapi import HTTPException

log = logging.getLogger('rigmetric.scheduler')
GRACE_SECONDS = 120


async def Set_Reason(conn, job_id, host_id, reason):
    row = await (await conn.execute('UPDATE jobs SET reason = %s WHERE id = %s AND reason IS DISTINCT FROM %s RETURNING id', (reason, job_id, reason))).fetchone()
    if row:
        await Send_Event(conn, 'job.waiting', host_id=host_id, payload={'job_id': job_id, 'reason': reason})


async def Queue_Due_Schedules(conn, now):
    due = await (await conn.execute(
        """SELECT s.*, p.steps FROM schedules s JOIN plans p ON p.id = s.plan_id WHERE s.enabled AND s.next_run_at <= %s FOR UPDATE OF s SKIP LOCKED""", (now,))).fetchall()
    for s in due:
        late = (now - s['next_run_at']).total_seconds()
        if late > GRACE_SECONDS and s['misfire'] == 'skip':
            job = await (await conn.execute(
                "INSERT INTO jobs (plan_id, host_id, schedule_id, trigger, status, reason, steps, finished_at, created_by_id) VALUES (%s, %s, %s, 'schedule', 'missed', %s, %s, now(), %s) RETURNING id",
                (s['plan_id'], s['host_id'], s['id'], f"scheduled for {s['next_run_at'].isoformat()}; the server was not running, so it was skipped", Jsonb(s['steps']), s['created_by_id']))).fetchone()
            await Send_Event(conn, 'job.missed', host_id=s['host_id'], payload={'job_id': job['id'], 'schedule_id': s['id']})
        else:
            reason = f'run late by {int(late)} seconds' if late > GRACE_SECONDS else None
            status, steps = 'queued', s['steps']
            try:
                steps, _ = await Validate_CloudQueue(conn, s['host_id'], steps, confirmed=s['cloud_confirmed'])
            except HTTPException as error:
                status, reason = 'skipped', str(error.detail)
            job = await (await conn.execute(
                "INSERT INTO jobs (plan_id, host_id, schedule_id, trigger, reason, steps, created_by_id, cloud_confirmed, status, finished_at) VALUES (%s, %s, %s, 'schedule', %s, %s, %s, %s, %s, CASE WHEN %s = 'skipped' THEN now() END) RETURNING id",
                (s['plan_id'], s['host_id'], s['id'], reason, Jsonb(steps), s['created_by_id'], s['cloud_confirmed'], status, status))).fetchone()
            await Send_Event(conn, 'job.queued' if status == 'queued' else 'job.finished', host_id=s['host_id'], payload={'job_id': job['id'], 'schedule_id': s['id'], 'late_seconds': int(late)})
        nxt = Get_NextRun(s, after=now)
        await conn.execute('UPDATE schedules SET last_run_at = %s, next_run_at = %s, enabled = %s WHERE id = %s', (now, nxt, nxt is not None, s['id']))


async def Dispatch_Jobs(app, conn):
    hosts = await (await conn.execute("SELECT DISTINCT host_id FROM jobs WHERE status = 'queued'")).fetchall()
    for h in hosts:
        host_id = h['host_id']
        host = await (await conn.execute('SELECT id, name, profile FROM hosts WHERE id = %s FOR NO KEY UPDATE SKIP LOCKED', (host_id,))).fetchone()
        if not host:
            continue
        job = await (await conn.execute("SELECT id, steps, cloud_confirmed FROM jobs WHERE host_id = %s AND status = 'queued' ORDER BY (trigger = 'reference') DESC, queued_at LIMIT 1", (host_id,))).fetchone()
        if not job:
            continue
        if await (await conn.execute("SELECT 1 FROM jobs WHERE host_id = %s AND status = 'running'", (host_id,))).fetchone():
            await Set_Reason(conn, job['id'], host_id, 'waiting: another job is running on this host')
        elif (host['profile'] or {}).get('maintenance'):
            await Set_Reason(conn, job['id'], host_id, 'host is in maintenance')
        elif not app.state.agents.Is_Online(host_id):
            await Set_Reason(conn, job['id'], host_id, 'host is offline')
        elif (host['profile'] or {}).get('update_pending'):
            await Set_Reason(conn, job['id'], host_id, 'agent update pending')
        else:
            try:
                job['steps'], _ = await Validate_CloudQueue(conn, host_id, job['steps'], confirmed=job['cloud_confirmed'])
            except HTTPException as error:
                await Set_Reason(conn, job['id'], host_id, error.detail)
                continue
            reason = await Check_DispatchBudget(conn, job['id'], job['steps'])
            if reason:
                await Set_Reason(conn, job['id'], host_id, reason)
                continue
            await conn.execute('UPDATE jobs SET steps = %s WHERE id = %s', (Jsonb(job['steps']), job['id']))
            await conn.execute("UPDATE jobs SET status = 'running', started_at = now(), attempts = attempts + 1, reason = NULL, progress = '{}' WHERE id = %s", (job['id'],))
            if await app.state.agents.Send(host_id, {'type': 'job.start', 'job_id': str(job['id']), 'steps': job['steps']}):
                await Send_Event(conn, 'job.started', host_id=host_id, payload={'job_id': job['id'], 'host': host['name']})
            else:
                await conn.rollback()


async def Tick(app):
    now = datetime.now(timezone.utc)
    async with app.state.pool.connection() as conn:
        await Queue_Due_Schedules(conn, now)
        await conn.commit()
        await Enforce_RunningBudgets(app, conn)
        await conn.commit()
        await Dispatch_Jobs(app, conn)
        await conn.commit()
        await Push_Updates(app, conn)
        await conn.commit()


async def Run_Scheduler(app, interval=3.0):
    while True:
        try:
            await Tick(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception('scheduler tick failed')
        await asyncio.sleep(interval)
