"""Cloud job snapshots and provider-reported usage. Costs use decimal USD, never stream chunk estimates."""
import copy
from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from .cloud_providers import Get_CloudEngines, Require_CloudAccess
from .events import Dump_Json, Send_Event
from .testcatalog import BY_ID, PUBLIC_SETS, Get_QualitySize, Test_Plan


def Get_Cost(prices, input_tokens, output_tokens, cached_tokens=0):
    inputs, outputs = prices.get('input_price'), prices.get('output_price')
    if not inputs or not outputs or Decimal(str(inputs)) <= 0 or Decimal(str(outputs)) <= 0:
        return None
    cached = prices.get('cached_input_price')
    if cached_tokens and cached is not None and Decimal(str(cached)) <= 0:
        return None
    cached_price = Decimal(str(cached)) if cached is not None else Decimal(str(inputs))
    return (Decimal(input_tokens - cached_tokens) * Decimal(str(inputs)) + Decimal(output_tokens) * Decimal(str(outputs)) + Decimal(cached_tokens) * cached_price) / 1000000


async def Snapshot_Steps(conn, host_id, steps):
    """Rebuild server-owned fields at dispatch; a queued job cannot supply its own endpoint or prices."""
    host = await (await conn.execute('SELECT profile FROM hosts WHERE id = %s', (host_id,))).fetchone()
    if host is None:
        raise HTTPException(404, 'host not found')
    cloud_host = bool((host['profile'] or {}).get('cloud'))
    known = {e['name']: e for e in await Get_CloudEngines(conn)}
    result = copy.deepcopy(steps)
    for index, step in enumerate(result):
        p = step.setdefault('params', {})
        p.pop('_cloud', None)
        if step['test'] == 'speed.multi' and any(str(t.get('engine', '')).startswith('cloud-') for t in p.get('targets', [])):
            Require_CloudAccess()
            raise HTTPException(422, 'cloud engines cannot run several-model hardware tests')
        name = p.get('engine') or (next(iter(known), None) if cloud_host else None)
        if not cloud_host and not str(name or '').startswith('cloud-'):
            continue
        Require_CloudAccess()
        if not cloud_host:
            raise HTTPException(422, 'cloud engines require a dedicated cloud agent host')
        e = known.get(name)
        if e is None or not e['runnable']:
            raise HTTPException(422, 'cloud provider is disabled, has no key, or the model is no longer configured')
        if (p.get('base_url') and p['base_url'] != e['base_url']) or (p.get('model') and p['model'] != e['model']) or p.get('gpus'):
            raise HTTPException(422, 'cloud endpoint, model and GPU overrides are not supported')
        if step['test'] in ('speed.multi', 'load.coldstart'):
            raise HTTPException(422, 'cloud endpoints cannot run local hardware or several-model tests')
        p['engine'], p['_cloud'] = name, {**e, 'step_index': index}
    return result


async def Get_JobEngine(conn, host_id, job_id, step_index):
    job = await (await conn.execute('SELECT * FROM jobs WHERE id = %s AND host_id = %s', (job_id, host_id))).fetchone()
    if job is None or not isinstance(step_index, int) or not 0 <= step_index < len(job['steps']):
        raise HTTPException(403, 'cloud job does not belong to this host or step')
    e = (job['steps'][step_index].get('params') or {}).get('_cloud')
    if not e:
        raise HTTPException(403, 'this job has no authorised cloud engine')
    return job, e


async def Record_Usage(conn, host_id, message):
    request_id = UUID(message['request_id'])
    job, e = await Get_JobEngine(conn, host_id, message['job_id'], message['step_index'])
    usage = message['usage']
    values = [usage.get(k, 0) for k in ('input_tokens', 'output_tokens', 'cached_tokens')]
    if any(type(v) is not int or v < 0 or v > 1000000000 for v in values) or values[2] > values[0]:
        raise HTTPException(422, 'invalid cloud token usage')
    known = usage.get('known') is True
    from .cloud_providers import Find_Provider
    from .cloud_budgets import Lock_CloudBudget
    await Lock_CloudBudget(conn)
    await Find_Provider(conn, e['provider_id'], lock=True)
    reservation = await (await conn.execute('SELECT * FROM cloud_spend WHERE request_id = %s AND host_id = %s AND job_id = %s AND step_index = %s', (request_id, host_id, job['id'], message['step_index']))).fetchone()
    if reservation is None:
        raise HTTPException(403, 'cloud usage needs a server-authorised request')
    if reservation['settled']:
        return
    cost = Get_Cost(reservation['prices'], *values) if known else None
    run = await (await conn.execute("SELECT id FROM runs WHERE job_id = %s AND host_id = %s AND settings->'cloud'->>'step_index' = %s AND status IN ('running', 'stopped by budget') ORDER BY started_at DESC LIMIT 1", (job['id'], host_id, str(message['step_index'])))).fetchone()
    run_id = reservation['run_id'] or (run['id'] if run else None)
    await conn.execute('UPDATE cloud_spend SET run_id = %s, input_tokens = %s, output_tokens = %s, cached_tokens = %s, cost_usd = %s, settled = %s, active = false WHERE request_id = %s', (run_id, *values, cost, known, request_id))
    if run_id:
        await Update_RunCost(conn, run_id)
    await Send_Event(conn, 'cloud.usage', host_id=host_id, run_id=run_id, payload={'provider_id': e['provider_id']})


async def Get_RunCost(conn, run_id):
    row = await (await conn.execute('''SELECT count(*) AS requests, COALESCE(sum(input_tokens), 0) AS input_tokens, COALESCE(sum(output_tokens), 0) AS output_tokens,
                                      COALESCE(sum(cached_tokens), 0) AS cached_tokens, sum(cost_usd) AS usd,
                                      count(*) FILTER (WHERE cost_usd IS NULL) AS unknown_requests FROM cloud_spend WHERE run_id = %s''', (run_id,))).fetchone()
    for key in ('input_tokens', 'output_tokens', 'cached_tokens'):
        row[key] = int(row[key])
    if row['unknown_requests']:
        row['usd'] = None
    run = await (await conn.execute("SELECT settings#>'{cloud,prices}' AS prices FROM runs WHERE id = %s", (run_id,))).fetchone()
    row['price_set'] = bool(run and Get_Cost(run['prices'] or {}, row['input_tokens'], row['output_tokens'], row['cached_tokens']) is not None)
    return row


async def Update_RunCost(conn, run_id):
    cost = await Get_RunCost(conn, run_id)
    await conn.execute("UPDATE runs SET summary = summary || jsonb_build_object('cost', %s::jsonb) WHERE id = %s AND gpu_mode = 'cloud'", (Jsonb(cost, dumps=Dump_Json), run_id))


def Get_CloudEstimate(step, engine):
    """A planning range, with explicit assumptions, rather than a promise about a provider's bill."""
    import math
    test = step['test']
    params = {**BY_ID[test]['params'], **step.get('params', {})}

    def Get_Number(key, default, minimum=1, maximum=1000000):
        value = params.get(key, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not minimum <= value <= maximum:
            raise HTTPException(422, f'{test}: {key} must be between {minimum} and {maximum}')
        return value

    def Get_List(key, default):
        value = params.get(key, default)
        values = value if isinstance(value, list) else [value]
        if not values or len(values) > 100 or any(type(v) is not int or not 1 <= v <= 1000000 for v in values):
            raise HTTPException(422, f'{test}: {key} needs positive integers up to one million')
        return values

    output = int(Get_Number('output_tokens', 128))
    warmup = int(Get_Number('warmup', 1, 0, 1000))
    assumptions = 'Input tokens are estimated from the requested prompt length; the high estimate allows full output and up to four attempts per request.'
    if test in ('speed.short', 'speed.context'):
        lengths = Get_List('prompt_tokens', 256)
        runs = int(Get_Number('runs', 1 if test == 'speed.context' else 3, 1, 100000))
        calibration = 0 if params.get('_connection_test') is True else 4
        requests = len(lengths) * (runs + warmup + calibration)
        inputs = sum(lengths) * (runs + warmup + calibration)
    elif test == 'load.concurrency':
        levels = Get_List('concurrency', [1, 2, 4])
        if max(levels) > engine['request_concurrency']:
            raise HTTPException(422, 'increase the provider request concurrency before running this concurrency sweep')
        requests = len(levels) * (int(Get_Number('requests', 10, 1, 100000)) + warmup) + 4
        inputs = requests * int(Get_Number('prompt_tokens', 550))
    else:
        thinking = params.get('thinking') == 'on'
        public = PUBLIC_SETS.get(test.removeprefix('quality.'))
        default_size, maximum = Get_QualitySize(test, params)
        requests = int(Get_Number('size', default_size, 1, maximum)) + 6   # the questions and the template check's probes
        prompt, limit, thinking_limit = {
            'quality.longcontext': (10500, 4096, 12288),
            'quality.needle': (32000, 4096, 12288),
            'quality.tools': (900, 1024, 16384),
            'quality.instructions': (200, 1024, 16384),
        }.get(test, (400, 4096, 16384))
        if public:
            prompt, limit = public[2:4]
        inputs, output = requests * prompt, thinking_limit if thinking else limit
        assumptions = 'Quality questions assume the typical prompt length of each set. The high estimate allows the full output limit (with thinking on, the reasoning budget) and up to four attempts.'
    if requests > 100000:
        raise HTTPException(422, 'cloud plans are limited to an estimated 100000 requests per step')
    low = Get_Cost(engine['prices'], max(1, inputs // 2), requests)
    high = Get_Cost(engine['prices'], inputs * 6, requests * output * 4)
    return {'requests': requests, 'input_tokens_assumed': inputs, 'output_tokens_limit': output,
            'min_usd': str(low) if low is not None else None, 'max_usd': str(high) if high is not None else None, 'assumptions': assumptions}


async def Validate_CloudQueue(conn, host_id, steps, confirmed=None):
    if problems := Test_Plan(steps):
        raise HTTPException(422, '. '.join(problems))
    snapshots = await Snapshot_Steps(conn, host_id, steps)
    estimates = []
    for step in snapshots:
        engine = step['params'].get('_cloud')
        if not engine:
            continue
        if engine['budget_enabled']:
            if not engine['job_cap_usd'] and not engine['monthly_cap_usd']:
                raise HTTPException(422, 'budgets are enabled but no job or monthly cap is set')
            if Get_Cost(engine['prices'], 1, 1) is None or engine['prices'].get('cached_input_price') == '0.000000000000':
                raise HTTPException(422, 'budgeted cloud runs require prices greater than zero')
        estimate = Get_CloudEstimate(step, engine)
        engine['estimate_max_usd'] = estimate['max_usd']
        estimates.append({'provider': engine['engine'], 'model': engine['model'], 'budget_enabled': engine['budget_enabled'], **estimate})
    cloud = bool(estimates)
    if cloud and confirmed is False:
        raise HTTPException(409, 'review the cloud cost estimate and confirm this paid run with cloud_confirmed=true')
    known = all(e['min_usd'] is not None and e['max_usd'] is not None for e in estimates)
    return snapshots, {'cloud': cloud, 'min_usd': str(sum(Decimal(e['min_usd']) for e in estimates)) if cloud and known else None,
                       'max_usd': str(sum(Decimal(e['max_usd']) for e in estimates)) if cloud and known else None,
                       'steps': estimates, 'note': 'Estimates are not spend limits. Unknown or zero prices mean no price set. Budgets are optional and apply only when enabled.'}
