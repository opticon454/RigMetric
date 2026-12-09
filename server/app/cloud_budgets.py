"""Serialised request admission and optional USD budgets. Unknown usage keeps its reservation."""
import datetime
import os
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from .auth import Get_AuthMode
from .cloud_providers import Find_Provider, Get_ProviderKey, Require_CloudAccess
from .cloud_runs import Get_Cost, Get_JobEngine
from .events import Send_Event


async def Lock_CloudBudget(conn):
    # One lock order covers jobs spanning several providers as well as individual requests.
    await conn.execute('SELECT pg_advisory_xact_lock(727304)')


def Get_ServerTimezone():
    if os.environ.get('TZ'):
        return ZoneInfo(os.environ['TZ'])
    try:
        with open('/etc/localtime', 'rb') as zone:
            return ZoneInfo.from_file(zone)
    except OSError:
        return datetime.datetime.now().astimezone().tzinfo


def Get_MonthBounds(now=None):
    now = (now or datetime.datetime.now(datetime.timezone.utc)).astimezone(Get_ServerTimezone())
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start, end


async def Get_MonthSpend(conn, provider_id, now=None):
    start, end = Get_MonthBounds(now)
    return await (await conn.execute('''SELECT COALESCE(sum(cost_usd) FILTER (WHERE ts >= %s AND ts < %s), 0) AS spent,
        COALESCE(sum(reserved_usd) FILTER (WHERE NOT settled), 0) AS reserved,
        count(*) FILTER (WHERE ts >= %s AND ts < %s AND cost_usd IS NULL AND (settled OR reserved_usd = 0)) AS unknown
        FROM cloud_spend WHERE provider_id = %s''', (start, end, start, end, provider_id))).fetchone()


def Get_EffectiveCaps(engine, provider):
    enabled = engine['budget_enabled'] or provider['budget_enabled']
    caps = {}
    for key in ('job_cap_usd', 'monthly_cap_usd'):
        values = [Decimal(str(p[key])) for p in (engine, provider) if p['budget_enabled'] and p.get(key) is not None]
        caps[key] = min(values) if values else None
    return enabled, caps


async def Check_Budget(conn, job_id, engine, provider, estimate, include_reserved=True, check_job=True):
    enabled, caps = Get_EffectiveCaps(engine, provider)
    if not enabled:
        return None
    if all(v is None for v in caps.values()):
        return 'budgets are enabled but no cap is set'
    if estimate is None or (engine['prices'].get('cached_input_price') is not None and Decimal(engine['prices']['cached_input_price']) <= 0):
        return 'budget checks require input and output prices greater than zero'
    if check_job and caps['job_cap_usd'] is not None:
        job = await (await conn.execute('SELECT COALESCE(sum(COALESCE(cost_usd, CASE WHEN %s THEN reserved_usd ELSE 0 END)), 0) AS spent FROM cloud_spend WHERE job_id = %s AND provider_id = %s', (include_reserved, job_id, provider['id']))).fetchone()
        if job['spent'] + estimate > caps['job_cap_usd']:
            return 'job budget reached'
    if caps['monthly_cap_usd'] is not None:
        month = await Get_MonthSpend(conn, provider['id'])
        if month['unknown']:
            return 'monthly budget cannot be checked because earlier requests have no price'
        if month['spent'] + (month['reserved'] if include_reserved else 0) + estimate > caps['monthly_cap_usd']:
            return 'monthly budget reached'
    return None


async def Reserve_Request(conn, host_id, message):
    Require_CloudAccess()
    await Lock_CloudBudget(conn)
    job, engine = await Get_JobEngine(conn, host_id, message['job_id'], message['step_index'])
    if not job['cloud_confirmed']:
        return {'allowed': False, 'reason': 'this cloud job has no cost confirmation'}
    if job['status'] != 'running':
        return {'allowed': False, 'reason': job['reason'] or 'the cloud job is no longer running'}
    provider = await Find_Provider(conn, engine['provider_id'], lock=True)
    if not provider['enabled'] or not Get_ProviderKey(provider['id']):
        return {'allowed': False, 'reason': 'cloud provider is disabled or has no key'}
    run_id = message.get('run_id') or None
    if run_id and not await (await conn.execute("SELECT 1 FROM runs WHERE id = %s AND host_id = %s AND job_id = %s AND settings->'cloud'->>'step_index' = %s", (run_id, host_id, job['id'], str(message['step_index'])))).fetchone():
        raise HTTPException(403, 'the cloud request run does not belong to this job and step')
    request_id = UUID(message['request_id'])
    if await (await conn.execute('SELECT 1 FROM cloud_spend WHERE request_id = %s', (request_id,))).fetchone():
        return {'allowed': False, 'reason': 'this request has already been authorised'}
    inputs, outputs = message.get('input_limit'), message.get('output_limit')
    if any(type(v) is not int or v < 1 or v > 10000000 for v in (inputs, outputs)):
        raise HTTPException(422, 'cloud request token limits must be positive integers up to ten million')
    prices = engine['prices']
    upper_prices = {**prices, 'input_price': str(max(Decimal(prices.get('input_price') or '0'), Decimal(prices.get('cached_input_price') or '0')))}
    estimate = Get_Cost(upper_prices, inputs, outputs)
    reason = await Check_Budget(conn, job['id'], engine, provider, estimate)
    if reason:
        return {'allowed': False, 'budget': True, 'reason': 'stopped by budget: ' + reason}
    active = (await (await conn.execute('SELECT count(*) AS n FROM cloud_spend WHERE provider_id = %s AND active', (provider['id'],))).fetchone())['n']
    if active >= provider['request_concurrency']:
        return {'allowed': False, 'retry': True, 'reason': 'waiting for provider request capacity'}
    await conn.execute('''INSERT INTO cloud_spend (request_id, provider_id, model_id, host_id, job_id, step_index, prices, reserved_usd, input_limit, output_limit, active, run_id)
                          VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, true, %s)''',
                       (request_id, provider['id'], engine['model_id'], host_id, job['id'], message['step_index'], Jsonb(prices), estimate or 0, inputs, outputs, run_id))
    await Send_Event(conn, 'cloud.reserved', host_id=host_id, payload={'provider_id': engine['provider_id']})
    return {'allowed': True}


async def Check_DispatchBudget(conn, job_id, steps):
    await Lock_CloudBudget(conn)
    estimates, engines, providers = {}, {}, {}
    for step in steps:
        e = (step.get('params') or {}).get('_cloud')
        if not e:
            continue
        provider = await Find_Provider(conn, e['provider_id'], lock=True)
        estimate = Decimal(e['estimate_max_usd']) if e.get('estimate_max_usd') is not None else Get_Cost(e['prices'], 2048, 128)
        previous = estimates.get(e['provider_id'], Decimal(0))
        estimates[e['provider_id']] = None if previous is None or estimate is None else previous + estimate
        engines[e['provider_id']], providers[e['provider_id']] = e, provider
    for provider_id, estimate in estimates.items():
        engine, provider = engines[provider_id], providers[provider_id]
        _, caps = Get_EffectiveCaps(engine, provider)
        if estimate is not None and caps['job_cap_usd'] is not None:
            estimate = min(estimate, caps['job_cap_usd'])
        reason = await Check_Budget(conn, job_id, engine, provider, estimate, check_job=False)
        if reason:
            return reason
    return None


async def Get_BudgetReason(conn, job_id, reason):
    if not reason or not reason.startswith('stopped by budget'):
        return reason
    row = await (await conn.execute('SELECT sum(cost_usd) AS usd, count(*) FILTER (WHERE cost_usd IS NULL) AS unknown FROM cloud_spend WHERE job_id = %s', (job_id,))).fetchone()
    cost = 'unknown' if row['unknown'] else 'US$' + str(row['usd'] or 0)
    return reason.split(' (cost so far:', 1)[0] + f' (cost so far: {cost})'


async def Stop_Job(app, conn, job, reason):
    reason = await Get_BudgetReason(conn, job['id'], reason)
    changed = await (await conn.execute("UPDATE jobs SET status = 'failed', reason = %s, finished_at = now() WHERE id = %s AND status = 'running' RETURNING id", (reason, job['id']))).fetchone()
    if changed:
        await conn.execute('UPDATE cloud_spend SET active = false WHERE job_id = %s', (job['id'],))
        await conn.execute("UPDATE runs SET status = %s, finished_at = now() WHERE job_id = %s AND status = 'running'", ('stopped by budget' if 'budget' in reason else 'failed', job['id']))
        await Send_Event(conn, 'job.finished', host_id=job['host_id'], payload={'job_id': job['id'], 'status': 'failed', 'reason': reason})
        await app.state.agents.Send(job['host_id'], {'type': 'job.cancel', 'job_id': str(job['id']), 'reason': reason})


async def Enforce_RunningBudgets(app, conn):
    await Lock_CloudBudget(conn)
    jobs = await (await conn.execute("SELECT * FROM jobs WHERE status = 'running' AND steps::text LIKE '%%\"_cloud\"%%'")).fetchall()
    for job in jobs:
        for step in job['steps']:
            engine = (step.get('params') or {}).get('_cloud')
            if not engine:
                continue
            provider = await Find_Provider(conn, engine['provider_id'])
            reason = None
            if Get_AuthMode() not in ('multi', 'shared'):
                reason = 'cloud providers require multi-user or shared-password mode'
            elif not provider['enabled'] or not Get_ProviderKey(provider['id']):
                reason = 'cloud provider is disabled or has no key'
            else:
                reason = await Check_Budget(conn, job['id'], engine, provider, Decimal('0.000000000001'), include_reserved=False)
                if reason:
                    reason = 'stopped by budget: ' + reason
            if reason:
                await Stop_Job(app, conn, job, reason)
                break
