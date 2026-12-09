"""Protected cloud settings, immutable prices and authorisation of paid requests."""
import json
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from app import main
from tests.helpers import Served
from tests.test_single_user import BROWSER, PASSWORD

PROVIDER = {'name': 'Example cloud', 'kind': 'openai', 'base_url': 'https://api.example.test/v1',
            'models': [{'model': 'example-model', 'label': 'Example model'}]}


@pytest_asyncio.fixture
async def site(database_url, monkeypatch, tmp_path):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'on')
    monkeypatch.setenv('RIGMETRIC_MULTI_USER', 'false')
    monkeypatch.setenv('RIGMETRIC_SHARED_SECRET', 'true')
    monkeypatch.setenv('RIGMETRIC_ACCESS_PASSWORD', PASSWORD)
    monkeypatch.setenv('RIGMETRIC_MANAGED_SECRETS_DIR', str(tmp_path / 'secrets'))
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '600')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    served = Served(main.Create_App())
    await served.Start()
    served.secrets = tmp_path / 'secrets'
    yield served
    await served.Stop()


@pytest_asyncio.fixture
async def client(site):
    async with httpx.AsyncClient(base_url=site.url, headers=BROWSER) as c:
        assert (await c.post('/api/auth/login', json={'password': PASSWORD})).status_code == 200
        yield c


async def Make_Provider(client, **changes):
    body = {**PROVIDER, **changes}
    r = await client.post('/api/cloud-providers', json=body)
    assert r.status_code == 201, r.text
    return r.json()['id']


async def test_cloud_settings_have_empty_prices_are_editable_and_audited(client, site):
    provider_id = await Make_Provider(client)
    listed = (await client.get('/api/cloud-providers')).json()
    p = next(p for p in listed['providers'] if p['id'] == provider_id)
    assert listed['available'] is True and p['budget_enabled'] is False and p['request_concurrency'] == 1
    assert p['models'][0]['input_price'] is None and p['models'][0]['output_price'] is None
    m = p['models'][0]
    body = {**PROVIDER, 'models': [{k: v for k, v in m.items() if k != 'provider_id'}]}
    body['models'][0].update(input_price='1.25', output_price='2.75', price_date='2026-11-15')
    assert (await client.put('/api/cloud-providers/' + provider_id, json=body)).status_code == 200
    updated = next(p for p in (await client.get('/api/cloud-providers')).json()['providers'] if p['id'] == provider_id)
    assert updated['models'][0]['input_price'] == '1.250000000000'
    audit = (await client.get('/api/audit?limit=500')).json()
    assert {a['action'] for a in audit if a['target'] == provider_id} >= {'cloud_provider.created', 'cloud_provider.updated'}
    assert (await client.put('/api/cloud-providers/' + provider_id, json=PROVIDER)).status_code == 422


@pytest.mark.parametrize('mode', ['open', 'off'])
async def test_open_and_development_modes_refuse_cloud_changes(client, monkeypatch, mode):
    provider_id = await Make_Provider(client)
    monkeypatch.setenv('RIGMETRIC_SHARED_SECRET', 'false')
    monkeypatch.setenv('RIGMETRIC_AUTH', mode if mode == 'off' else 'on')
    for method, path in [('post', ''), ('put', '/' + provider_id)]:
        response = await getattr(client, method)('/api/cloud-providers' + path, json=PROVIDER)
        assert response.status_code == 403, response.text
        assert 'RIGMETRIC_SHARED_SECRET' in response.json()['detail']
    assert (await client.get('/api/cloud-providers')).json()['available'] is False


@pytest.mark.parametrize('changes', [
    {'base_url': 'https://user:secret@example.test'}, {'base_url': 'https://example.test?key=secret'},
    {'extra_headers': {'Authorization': 'Bearer secret'}}, {'extra_headers': {'x-api-key': 'secret'}},
    {'request_concurrency': 0}, {'job_cap_usd': '-1'}, {'kind': 'unknown'},
    {'kind': 'azure-openai'}, {'models': [{'model': 'm', 'label': 'M', 'input_price': 'NaN'}]},
    {'models': [{'model': 'm', 'label': 'M', 'output_price': '-1'}]},
])
async def test_provider_validation_prevents_secret_fields_and_invalid_prices(client, changes):
    r = await client.post('/api/cloud-providers', json={**PROVIDER, **changes})
    assert r.status_code == 422, r.text


async def test_cloud_routes_require_an_administrator(site):
    from app.auth import Hash_Password
    async with site.app.state.pool.connection() as conn:
        name = 'cloud-viewer-' + uuid4().hex[:8]
        await conn.execute('INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s)', (name, Hash_Password(PASSWORD), 'viewer'))
        await conn.commit()
    import os
    os.environ['RIGMETRIC_MULTI_USER'] = 'true'
    async with httpx.AsyncClient(base_url=site.url, headers=BROWSER) as c:
        assert (await c.post('/api/auth/login', json={'username': name, 'password': PASSWORD})).status_code == 200
        assert (await c.get('/api/cloud-providers')).status_code == 403
        assert (await c.post('/api/cloud-providers', json=PROVIDER)).status_code == 403


async def test_cloud_keys_reuse_protected_engine_files_and_never_enter_public_data(client, site, monkeypatch):
    import stat
    provider_id = await Make_Provider(client)
    path = '/api/cloud-providers/' + provider_id
    secret = 'example-cloud-key-only-in-managed-file'
    assert (await client.put(path + '/key', json={'key': secret})).json() == {'has_key': True}
    files = list((site.secrets / 'engine-keys' / 'cloud').iterdir())
    assert len(files) == 1 and stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert files[0].read_text() == secret
    listed = (await client.get('/api/cloud-providers')).json()
    assert next(p for p in listed['providers'] if p['id'] == provider_id)['has_key'] is True
    assert secret not in json.dumps(listed)
    assert (await client.post(path + '/test')).status_code == 409   # never calls a provider from the server
    for mode in ('open', 'off'):
        monkeypatch.setenv('RIGMETRIC_SHARED_SECRET', 'false')
        monkeypatch.setenv('RIGMETRIC_AUTH', 'off' if mode == 'off' else 'on')
        for method, suffix, body in [('put', '/key', {'key': secret}), ('delete', '/key', None), ('post', '/test', None)]:
            args = {'json': body} if body else {}
            response = await getattr(client, method)(path + suffix, **args)
            assert response.status_code == 403, response.text
    monkeypatch.setenv('RIGMETRIC_AUTH', 'on')
    monkeypatch.setenv('RIGMETRIC_SHARED_SECRET', 'true')
    assert (await client.delete(path + '/key')).status_code == 204
    assert not list(files[0].parent.iterdir())
    audit = (await client.get('/api/audit?limit=500')).json()
    assert {a['action'] for a in audit if a['target'] == provider_id} >= {'cloud_key.set', 'cloud_key.removed'}
    assert secret not in json.dumps(audit)
    async with site.app.state.pool.connection() as conn:
        rows = await (await conn.execute('SELECT row_to_json(p)::text AS raw FROM cloud_providers p')).fetchall()
        assert all(secret not in r['raw'] for r in rows)


async def Connect_Cloud(site, client):
    import asyncio
    from websockets.asyncio.client import connect
    host = (await client.post('/api/hosts', json={'name': 'cloud-' + uuid4().hex[:8]})).json()
    ws = await connect(site.url.replace('http', 'ws') + '/ws/agent', additional_headers={'Authorization': 'Bearer ' + host['token']})
    await ws.send(json.dumps({'type': 'hello', 'cloud': True, 'capabilities': ['cloud', 'endpoint'], 'hardware': {}, 'engines': []}))
    assert json.loads(await asyncio.wait_for(ws.recv(), 10))['type'] == 'welcome'
    config = json.loads(await asyncio.wait_for(ws.recv(), 10))
    keys = json.loads(await asyncio.wait_for(ws.recv(), 10))
    assert config['type'] == 'engine.config' and keys['type'] == 'engine.keys'
    return host, ws, config, keys


async def test_cloud_configuration_and_keys_only_reach_cloud_hosts(client, site):
    provider_id = await Make_Provider(client)
    await client.put('/api/cloud-providers/' + provider_id + '/key', json={'key': 'example-in-memory-cloud-key'})
    host, ws, config, keys = await Connect_Cloud(site, client)
    try:
        mine = next(e for e in config['engines'] if e['provider_id'] == provider_id)
        assert mine['kind'] == 'openai' and mine['gpu_mode'] == 'cloud' and mine['runnable'] is True
        assert 'example-in-memory-cloud-key' not in json.dumps(config)
        assert keys['keys'][mine['name']] == 'example-in-memory-cloud-key'
        listed = next(h for h in (await client.get('/api/hosts')).json() if h['id'] == host['id'])
        assert listed['profile']['cloud'] is True
        assert 'example-in-memory-cloud-key' not in json.dumps(listed)
        assert not listed['hardware'].get('gpus')
        tested = await client.post('/api/cloud-providers/' + provider_id + '/test')
        assert tested.status_code == 200, tested.text
        assert (await client.get('/api/cloud-providers/' + provider_id + '/test/' + tested.json()['job_id'])).json()['status'] == 'queued'
    finally:
        await ws.close()


async def Prepare_CloudJob(site, client, **changes):
    from psycopg.types.json import Jsonb
    from app.cloud_runs import Snapshot_Steps
    from app.cloud_providers import Get_CloudEngines
    provider_id = await Make_Provider(client, **{'models': [{'model': 'priced', 'label': 'Priced example', 'input_price': '1', 'output_price': '2', 'cached_input_price': '0.25'}], **changes})
    await client.put('/api/cloud-providers/' + provider_id + '/key', json={'key': 'example-priced-key'})
    host = (await client.post('/api/hosts', json={'name': 'priced-' + uuid4().hex[:8]})).json()
    async with site.app.state.pool.connection() as conn:
        await conn.execute("UPDATE hosts SET profile = '{\"cloud\": true}' WHERE id = %s", (host['id'],))
        e = next(e for e in await Get_CloudEngines(conn) if e['provider_id'] == provider_id)
        steps = await Snapshot_Steps(conn, host['id'], [{'test': 'speed.short', 'params': {'engine': e['name']}}])
        job = await (await conn.execute("INSERT INTO jobs (host_id, steps, status, cloud_confirmed) VALUES (%s, %s, 'running', true) RETURNING id", (host['id'], Jsonb(steps)))).fetchone()
        await conn.commit()
    return host, str(job['id']), steps[0]['params']['_cloud']


async def Send_Usage(site, host, job_id, request_id=None, **usage):
    from app.agent_ws import Handle_Message
    request_id = request_id or str(uuid4())
    from app.cloud_budgets import Reserve_Request
    async with site.app.state.pool.connection() as conn:
        existing = await (await conn.execute('SELECT request_id FROM cloud_spend WHERE request_id = %s', (request_id,))).fetchone()
        if not existing:
            grant = await Reserve_Request(conn, host['id'], {'request_id': request_id, 'job_id': job_id, 'step_index': 0, 'input_limit': 1000, 'output_limit': 100})
            assert grant['allowed'], grant
            await conn.commit()
    await Handle_Message(site.app, host, {'type': 'cloud.usage', 'request_id': request_id, 'job_id': job_id, 'step_index': 0,
                                        'usage': {'known': True, 'input_tokens': 1000, 'output_tokens': 100, 'cached_tokens': 200, **usage}})
    return request_id


def test_cost_uses_decimal_prices_and_does_not_double_bill_cached_input():
    from decimal import Decimal
    from app.cloud_runs import Get_Cost
    prices = {'input_price': '1', 'output_price': '2', 'cached_input_price': '0.25'}
    assert Get_Cost(prices, 1000, 100, 200) == Decimal('0.00105')
    assert Get_Cost({**prices, 'cached_input_price': None}, 1000, 100, 200) == Decimal('0.0012')
    for field in ('input_price', 'output_price', 'cached_input_price'):
        assert Get_Cost({**prices, field: '0'}, 1000, 100, 200) is None
    assert Get_Cost({}, 1000, 100) is None


async def test_reported_usage_is_idempotent_and_run_prices_survive_provider_edits(site, client):
    from app.agent_ws import Handle_Message
    host, job_id, e = await Prepare_CloudJob(site, client)
    calibration_id = await Send_Usage(site, host, job_id)
    await Handle_Message(site.app, host, {'type': 'run.start', 'job_id': job_id, 'run': {'kind': 'speed', 'settings': {'cloud': {'step_index': 0, 'prices': {'input_price': '999'}}}}})
    async with site.app.state.pool.connection() as conn:
        run_id = str((await (await conn.execute('SELECT id FROM runs WHERE job_id = %s', (job_id,))).fetchone())['id'])
        await conn.execute('UPDATE cloud_models SET input_price = 999 WHERE id = %s', (e['model_id'],))
        await conn.commit()
    measured_id = await Send_Usage(site, host, job_id)
    await Send_Usage(site, host, job_id, request_id=measured_id)   # replay from the spool
    await Handle_Message(site.app, host, {'type': 'run.samples', 'run_id': run_id, 'samples': [{'seq': 0, 'prompt_tokens': 1000, 'output_tokens': 100, 'extra': {'request_id': measured_id}}]})
    await Handle_Message(site.app, host, {'type': 'run.finish', 'run_id': run_id, 'status': 'complete', 'summary': {'cost': {'usd': '0'}}})
    detail = (await client.get('/api/runs/' + run_id)).json()
    assert detail['run']['gpu_mode'] == 'cloud' and detail['run']['hardware'] == {}
    assert detail['run']['settings']['cloud']['prices']['input_price'] == '1.000000000000'
    cost = detail['run']['summary']['cost']
    assert cost['requests'] == 2 and cost['input_tokens'] == 2000 and cost['output_tokens'] == 200
    assert cost['cached_tokens'] == 400 and float(cost['usd']) == pytest.approx(0.0021)
    assert float(detail['samples'][0]['extra']['cost_usd']) == pytest.approx(0.00105)
    async with site.app.state.pool.connection() as conn:
        ids = await (await conn.execute('SELECT request_id FROM cloud_spend WHERE run_id = %s', (run_id,))).fetchall()
        assert {str(r['request_id']) for r in ids} == {calibration_id, measured_id}
    listed = (await client.get('/api/dashboards/cloud-cost')).json()
    assert next(r for r in listed if r['id'] == run_id)['gpu_mode'] == 'cloud'


async def Reserve(site, host, job_id, inputs=1000, outputs=100, run_id=None):
    from app.cloud_budgets import Reserve_Request
    request_id = str(uuid4())
    async with site.app.state.pool.connection() as conn:
        grant = await Reserve_Request(conn, host['id'], {'request_id': request_id, 'job_id': job_id, 'step_index': 0, 'run_id': run_id, 'input_limit': inputs, 'output_limit': outputs})
        await conn.commit()
    return request_id, grant


async def test_budgets_off_enforce_neither_cap(site, client):
    from app.cloud_budgets import Get_BudgetReason
    host, job_id, e = await Prepare_CloudJob(site, client, budget_enabled=False, job_cap_usd='0.000000000001', monthly_cap_usd='0.000000000001')
    request_id, grant = await Reserve(site, host, job_id)
    assert grant['allowed'] is True
    await Send_Usage(site, host, job_id, request_id=request_id)
    async with site.app.state.pool.connection() as conn:
        assert await Get_BudgetReason(conn, job_id, 'needle length exceeds the context budget') == 'needle length exceeds the context budget'
        assert (await (await conn.execute('SELECT status FROM jobs WHERE id = %s', (job_id,))).fetchone())['status'] == 'running'
    assert (await Reserve(site, host, job_id))[1]['allowed'] is True


async def test_job_budget_stops_before_the_next_request_and_keeps_results(site, client):
    from app.agent_ws import Handle_Message
    host, job_id, e = await Prepare_CloudJob(site, client, budget_enabled=True, job_cap_usd='0.002')
    request_id, grant = await Reserve(site, host, job_id)
    assert grant['allowed'] is True
    await Send_Usage(site, host, job_id, request_id=request_id)
    await Handle_Message(site.app, host, {'type': 'run.start', 'job_id': job_id, 'run': {'settings': {'cloud': {'step_index': 0}}}})
    async with site.app.state.pool.connection() as conn:
        run_id = str((await (await conn.execute('SELECT id FROM runs WHERE job_id = %s', (job_id,))).fetchone())['id'])
    await Handle_Message(site.app, host, {'type': 'run.samples', 'run_id': run_id, 'samples': [{'seq': 0, 'ok': True, 'extra': {'request_id': request_id}}]})
    await Handle_Message(site.app, host, {'type': 'cloud.request', 'request_id': str(uuid4()), 'job_id': job_id, 'step_index': 0, 'input_limit': 1000, 'output_limit': 100})
    await Handle_Message(site.app, host, {'type': 'job.finish', 'job_id': job_id, 'status': 'done'})   # cannot overwrite a server stop
    detail = (await client.get('/api/runs/' + run_id)).json()
    assert detail['run']['status'] == 'stopped by budget' and len(detail['samples']) == 1
    assert float(detail['run']['summary']['cost']['usd']) == pytest.approx(0.00105)
    job = next(j for j in (await client.get('/api/jobs')).json() if j['id'] == job_id)
    assert job['status'] == 'failed' and 'job budget reached' in job['reason']
    assert 'cost so far: US$0.00105' in job['reason']


async def test_monthly_cap_blocks_dispatch_and_stops_every_running_job(site, client):
    from psycopg.types.json import Jsonb
    from app.cloud_budgets import Check_DispatchBudget
    host, job_id, e = await Prepare_CloudJob(site, client, budget_enabled=True, monthly_cap_usd='0.0012')
    async with site.app.state.pool.connection() as conn:
        steps = (await (await conn.execute('SELECT steps FROM jobs WHERE id = %s', (job_id,))).fetchone())['steps']
        other = await (await conn.execute("INSERT INTO jobs (host_id, steps, status, cloud_confirmed) VALUES (%s, %s, 'running', true) RETURNING id", (host['id'], Jsonb(steps)))).fetchone()
        await conn.commit()
    request_id, grant = await Reserve(site, host, job_id)
    assert grant['allowed'] is True
    await Send_Usage(site, host, job_id, request_id=request_id, cached_tokens=0)
    async with site.app.state.pool.connection() as conn:
        jobs = await (await conn.execute('SELECT status, reason FROM jobs WHERE id = ANY(%s::uuid[])', ([job_id, str(other['id'])],))).fetchall()
        assert all(j['status'] == 'failed' and 'monthly budget reached' in j['reason'] for j in jobs)
        assert await Check_DispatchBudget(conn, str(uuid4()), steps) == 'monthly budget reached'


async def test_request_reservations_are_atomic_and_unknown_usage_retains_spend(site, client):
    import asyncio
    host, job_id, e = await Prepare_CloudJob(site, client, budget_enabled=True, job_cap_usd='0.0012', request_concurrency=2)
    grants = await asyncio.gather(Reserve(site, host, job_id), Reserve(site, host, job_id))
    assert sum(g['allowed'] for _, g in grants) == 1
    request_id = next(r for r, g in grants if g['allowed'])
    await Send_Usage(site, host, job_id, request_id=request_id, known=False)
    async with site.app.state.pool.connection() as conn:
        row = await (await conn.execute('SELECT active, settled, reserved_usd, cost_usd FROM cloud_spend WHERE request_id = %s', (request_id,))).fetchone()
        assert row['active'] is False and row['settled'] is False and float(row['reserved_usd']) == pytest.approx(0.0012) and row['cost_usd'] is None
    assert 'budget reached' in (await Reserve(site, host, job_id))[1]['reason']


async def test_spend_ledger_uses_server_calendar_month_and_keeps_pending_reservations(site, client, monkeypatch):
    from datetime import datetime, timezone
    from decimal import Decimal
    from app.cloud_budgets import Get_MonthBounds, Get_MonthSpend
    monkeypatch.setenv('TZ', 'Australia/Perth')
    now = datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)
    start, end = Get_MonthBounds(now)
    assert start.astimezone(timezone.utc) == datetime(2026, 2, 28, 16, tzinfo=timezone.utc)
    host, job_id, e = await Prepare_CloudJob(site, client)
    before = await Send_Usage(site, host, job_id, cached_tokens=0)
    after = await Send_Usage(site, host, job_id, cached_tokens=0)
    pending, grant = await Reserve(site, host, job_id)
    assert grant['allowed']
    async with site.app.state.pool.connection() as conn:
        await conn.execute('UPDATE cloud_spend SET ts = %s WHERE request_id = ANY(%s::uuid[])', (datetime(2026, 2, 28, 15, 59, tzinfo=timezone.utc), [before, pending]))
        await conn.execute('UPDATE cloud_spend SET ts = %s WHERE request_id = %s', (datetime(2026, 2, 28, 16, 0, tzinfo=timezone.utc), after))
        month = await Get_MonthSpend(conn, e['provider_id'], now)
        assert month['spent'] == Decimal('0.0012') and month['reserved'] == Decimal('0.0012')
        previous = await Get_MonthSpend(conn, e['provider_id'], datetime(2026, 2, 1, tzinfo=timezone.utc))
        assert previous['spent'] == Decimal('0.0012')


async def test_cloud_estimates_require_confirmation_and_validate_caps_keys_and_kinds(site, client):
    host, job_id, engine = await Prepare_CloudJob(site, client)
    steps = [{'test': 'speed.short', 'params': {'engine': engine['name']}}]
    body = {'host_id': host['id'], 'steps': steps}
    estimate = await client.post('/api/cloud-estimate', json=body)
    assert estimate.status_code == 200, estimate.text
    data = estimate.json()
    assert data['cloud'] and float(data['min_usd']) < float(data['max_usd']) and data['steps'][0]['requests'] == 8
    for params, requests in [({}, 1209), ({'sample': 'full'}, 12038), ({'size': 10}, 16)]:
        mmlu = {'test': 'quality.mmlupro', 'params': {'engine': engine['name'], **params}}
        estimate = await client.post('/api/cloud-estimate', json={**body, 'steps': [mmlu]})
        assert estimate.status_code == 200, estimate.text
        assert estimate.json()['steps'][0]['requests'] == requests
    assert (await client.post('/api/jobs', json=body)).status_code == 409
    made = await client.post('/api/jobs', json={**body, 'cloud_confirmed': True})
    assert made.status_code == 201 and made.json()['cloud_confirmed'] is True
    assert (await client.post('/api/jobs', json={**body, 'cloud_confirmed': True, 'via_ai': True})).status_code == 409
    async with site.app.state.pool.connection() as conn:
        await conn.execute('UPDATE cloud_providers SET budget_enabled = true WHERE id = %s', (engine['provider_id'],))
        await conn.commit()
    assert (await client.post('/api/jobs', json={**body, 'cloud_confirmed': True})).status_code == 422
    async with site.app.state.pool.connection() as conn:
        await conn.execute('UPDATE cloud_providers SET budget_enabled = false, enabled = false WHERE id = %s', (engine['provider_id'],))
        await conn.commit()
    assert (await client.post('/api/jobs', json={**body, 'cloud_confirmed': True})).status_code == 422
    async with site.app.state.pool.connection() as conn:
        await conn.execute('UPDATE cloud_providers SET enabled = true, kind = %s WHERE id = %s', ('anthropic', engine['provider_id']))
        await conn.commit()
    unsupported = {**body, 'steps': [{'test': 'load.coldstart', 'params': {'engine': engine['name']}}], 'cloud_confirmed': True}
    assert (await client.post('/api/jobs', json=unsupported)).status_code == 422
    await client.delete('/api/cloud-providers/' + engine['provider_id'] + '/key')
    assert (await client.post('/api/jobs', json={**body, 'cloud_confirmed': True})).status_code == 422


@pytest.mark.parametrize('mode', ['open', 'off'])
async def test_every_cloud_queue_path_and_engine_key_alias_refuses_open_access(site, client, monkeypatch, mode):
    host, job_id, engine = await Prepare_CloudJob(site, client)
    steps = [{'test': 'speed.short', 'params': {'engine': engine['name']}}]
    plan = (await client.post('/api/plans', json={'name': 'protected cloud plan', 'steps': steps})).json()
    async with site.app.state.pool.connection() as conn:
        await conn.execute("UPDATE jobs SET status = 'done' WHERE id = %s", (job_id,))
        await conn.commit()
    schedule_body = {'plan_id': plan['id'], 'host_id': host['id'], 'kind': 'cron', 'cron': '0 0 * * *', 'cloud_confirmed': True}
    schedule = await client.post('/api/schedules', json=schedule_body)
    assert schedule.status_code == 201, schedule.text
    monkeypatch.setenv('RIGMETRIC_SHARED_SECRET', 'false')
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off' if mode == 'off' else 'on')
    for path, body in [('/api/jobs', {'host_id': host['id'], 'steps': steps, 'cloud_confirmed': True}),
                       ('/api/cloud-estimate', {'host_id': host['id'], 'steps': steps}),
                       ('/api/jobs/' + job_id + '/rerun', {'cloud_confirmed': True}), ('/api/schedules', schedule_body)]:
        response = await client.post(path, json=body)
        assert response.status_code == 403 and 'RIGMETRIC_SHARED_SECRET' in response.text, response.text
    assert (await client.patch('/api/schedules/' + schedule.json()['id'], json={'enabled': True})).status_code == 403
    assert (await client.put('/api/hosts/' + host['id'] + '/engine-keys/' + engine['name'], json={'key': 'example-key'})).status_code == 403
    from app.cloud_budgets import Reserve_Request
    from fastapi import HTTPException
    async with site.app.state.pool.connection() as conn:
        with pytest.raises(HTTPException) as error:
            await Reserve_Request(conn, host['id'], {'job_id': job_id, 'step_index': 0})
        assert error.value.status_code == 403


async def test_changed_cloud_plans_need_new_schedule_confirmation_and_interrupted_cloud_jobs_do_not_auto_resume(site, client):
    from app.scheduler import Queue_Due_Schedules
    from app.agent_ws import Mark_Interrupted
    from datetime import datetime, timezone
    host, job_id, engine = await Prepare_CloudJob(site, client)
    steps = [{'test': 'speed.short', 'params': {'engine': engine['name']}}]
    plan = (await client.post('/api/plans', json={'name': 'cloud recurring', 'steps': steps})).json()
    schedule = await client.post('/api/schedules', json={'host_id': host['id'], 'plan_id': plan['id'], 'kind': 'cron', 'cron': '0 0 * * *', 'cloud_confirmed': True})
    assert schedule.status_code == 201, schedule.text
    assert (await client.put('/api/plans/' + plan['id'], json={'steps': steps})).status_code == 200
    async with site.app.state.pool.connection() as conn:
        now = datetime.now(timezone.utc)
        await conn.execute("UPDATE schedules SET next_run_at = %s, misfire = 'run_late' WHERE id = %s", (now, schedule.json()['id']))
        await Queue_Due_Schedules(conn, now)
        skipped = await (await conn.execute('SELECT status, reason FROM jobs WHERE schedule_id = %s', (schedule.json()['id'],))).fetchone()
        assert skipped['status'] == 'skipped' and 'confirm' in skipped['reason']
        await Mark_Interrupted(conn, host['id'], None)
        assert not await (await conn.execute("SELECT 1 FROM jobs WHERE host_id = %s AND trigger = 'resume'", (host['id'],))).fetchone()
        await conn.commit()


def test_non_code_quality_does_not_require_a_docker_socket():
    from app.testcatalog import BY_ID
    for test in ('quality.tools', 'quality.instructions', 'quality.reasoning', 'quality.longcontext', 'quality.needle'):
        assert 'docker' not in BY_ID[test]['needs']
    assert 'docker' in BY_ID['quality.coding']['needs']


@pytest.mark.parametrize('thinking, output_limit', [('off', 4096), ('on', 12288)])
def test_needle_cloud_estimate_uses_long_prompts(thinking, output_limit):
    from app.cloud_runs import Get_CloudEstimate
    estimate = Get_CloudEstimate({'test': 'quality.needle', 'params': {'size': 10, 'thinking': thinking}}, {'prices': {}})
    assert estimate['input_tokens_assumed'] == 16 * 32000
    assert estimate['output_tokens_limit'] == output_limit


async def test_multi_user_admins_can_configure_cloud_and_operators_can_confirm_runs(site, monkeypatch):
    from app.auth import Hash_Password
    monkeypatch.setenv('RIGMETRIC_MULTI_USER', 'true')
    names = {role: 'cloud-' + role + '-' + uuid4().hex[:8] for role in ('admin', 'operator')}
    async with site.app.state.pool.connection() as conn:
        for role, name in names.items():
            await conn.execute('INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s)', (name, Hash_Password(PASSWORD), role))
        await conn.commit()
    async with httpx.AsyncClient(base_url=site.url, headers=BROWSER) as admin, httpx.AsyncClient(base_url=site.url, headers=BROWSER) as operator:
        for c, role in ((admin, 'admin'), (operator, 'operator')):
            assert (await c.post('/api/auth/login', json={'username': names[role], 'password': PASSWORD})).status_code == 200
        provider_id = await Make_Provider(admin)
        assert (await admin.put('/api/cloud-providers/' + provider_id + '/key', json={'key': 'example-multi-user-key'})).status_code == 200
        provider = next(p for p in (await admin.get('/api/cloud-providers')).json()['providers'] if p['id'] == provider_id)
        host = (await admin.post('/api/hosts', json={'name': 'multi-cloud-' + uuid4().hex[:8]})).json()
        assert (await admin.patch('/api/hosts/' + host['id'] + '/profile', json={'cloud': True})).status_code == 200
        assert (await operator.get('/api/cloud-providers')).status_code == 403
        assert (await operator.post('/api/cloud-providers', json=PROVIDER)).status_code == 403
        body = {'host_id': host['id'], 'steps': [{'test': 'speed.short', 'params': {'engine': 'cloud-' + provider['models'][0]['id']}}]}
        estimate = await operator.post('/api/cloud-estimate', json=body)
        assert estimate.status_code == 200 and estimate.json()['cloud'] and estimate.json()['min_usd'] is None
        assert (await operator.post('/api/jobs', json={**body, 'cloud_confirmed': True})).status_code == 201


async def test_unpriced_uncertain_requests_do_not_become_free_when_monthly_budgets_are_enabled(site, client):
    from app.cloud_budgets import Check_DispatchBudget, Get_MonthSpend
    from app.cloud_runs import Validate_CloudQueue
    host, job_id, engine = await Prepare_CloudJob(site, client, models=[{'model': 'unpriced', 'label': 'Unpriced'}])
    await Send_Usage(site, host, job_id, known=False)
    async with site.app.state.pool.connection() as conn:
        month = await Get_MonthSpend(conn, engine['provider_id'])
        assert month['spent'] == 0 and month['reserved'] == 0 and month['unknown'] == 1
        await conn.execute('UPDATE cloud_models SET input_price = 1, output_price = 2 WHERE id = %s', (engine['model_id'],))
        await conn.execute('UPDATE cloud_providers SET budget_enabled = true, monthly_cap_usd = 1 WHERE id = %s', (engine['provider_id'],))
        steps, _ = await Validate_CloudQueue(conn, host['id'], [{'test': 'speed.short', 'params': {'engine': engine['name']}}], confirmed=True)
        assert 'earlier requests have no price' in await Check_DispatchBudget(conn, str(uuid4()), steps)
        await conn.commit()


async def test_calibration_for_the_next_run_and_late_usage_keep_their_own_costs(site, client):
    from app.agent_ws import Handle_Message
    host, job_id, engine = await Prepare_CloudJob(site, client)

    async def Start_Run():
        await Handle_Message(site.app, host, {'type': 'run.start', 'job_id': job_id, 'run': {'settings': {'cloud': {'step_index': 0}}}})
        async with site.app.state.pool.connection() as conn:
            return str((await (await conn.execute('SELECT id FROM runs WHERE job_id = %s ORDER BY started_at DESC LIMIT 1', (job_id,))).fetchone())['id'])

    await Send_Usage(site, host, job_id)   # calibration before the first run
    first = await Start_Run()
    await Send_Usage(site, host, job_id)
    await Handle_Message(site.app, host, {'type': 'run.finish', 'run_id': first})
    calibration = await Send_Usage(site, host, job_id)   # must not be charged to the completed first run
    second = await Start_Run()
    await Send_Usage(site, host, job_id)
    late_id, grant = await Reserve(site, host, job_id, run_id=second)
    assert grant['allowed']
    await Handle_Message(site.app, host, {'type': 'run.finish', 'run_id': second})
    await Send_Usage(site, host, job_id, request_id=late_id)
    one = (await client.get('/api/runs/' + first)).json()['run']['summary']['cost']
    two = (await client.get('/api/runs/' + second)).json()['run']['summary']['cost']
    assert one['requests'] == 2 and float(one['usd']) == pytest.approx(0.0021)
    assert two['requests'] == 3 and float(two['usd']) == pytest.approx(0.00315)
    async with site.app.state.pool.connection() as conn:
        row = await (await conn.execute('SELECT run_id FROM cloud_spend WHERE request_id = %s', (calibration,))).fetchone()
        assert str(row['run_id']) == second
