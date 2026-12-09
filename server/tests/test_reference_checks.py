import pytest

from app.agent_ws import Handle_Hello, Handle_Message
from tests.helpers import Add_TestRun
from tests.test_api import client
from tests.test_compare import Add_Answers


CONFIG = {'engine': 'reference-model', 'sets': ['reasoning', 'instructions'], 'size': 100}


def Inventory(agent='agent-v1', engine='engine-v1'):
    return {'agent_version': agent, 'engines': [{'name': CONFIG['engine'], 'engine_version': engine, 'configured': True},
                                                  {'name': 'discovered-model', 'configured': False}]}


async def Add_Host(client, name):
    host = (await client.post('/api/hosts', json={'name': name})).json()
    await Handle_Hello(client.app, host, Inventory())
    return host, f"/api/hosts/{host['id']}/reference"


async def Get_State(client, path):
    return (await client.get(path)).json()['reference_state']


async def Finish_Runs(client, host, job_id, right, method='reference-v1'):
    pool = client.app.state.pool
    runs = {}
    for name in CONFIG['sets']:
        await Handle_Message(client.app, host, {
            'type': 'run.start', 'job_id': job_id,
            'run': {'kind': 'quality', 'family': 'reference-model',
                    'settings': {'test': f'quality.{name}', 'set': name, 'template_check': {}}},
        })
        async with pool.connection() as conn:
            row = await (await conn.execute(
                "SELECT id FROM runs WHERE job_id = %s AND settings->>'set' = %s", (job_id, name),
            )).fetchone()
        run = row['id']
        await Add_Answers(pool, run, right)
        await Handle_Message(client.app, host, {'type': 'run.finish', 'run_id': run,
                                                'summary': {'method_id': method},
                                                'scores': [{'set_name': name, 'correct': right, 'total': 100, 'percent': right}]})
        runs[name] = str(run)
    return runs


async def Finish_Job(client, host, job_id, status='done', reason=None):
    await Handle_Message(client.app, host, {'type': 'job.finish', 'job_id': job_id, 'status': status, 'reason': reason})


async def Test_Held(client, run_id, held):
    assert (await client.get(f'/api/runs/{run_id}')).json()['run']['held'] is held


async def test_reference_triggers_holds_matches_and_releases(client):
    host, path = await Add_Host(client, 'reference-match-host')
    state = (await client.put(path, json=CONFIG)).json()['reference_state']
    assert state['status'] == 'checking'
    assert (await client.post(f'{path}/check')).status_code == 409
    job_id = state['job_id']
    await Handle_Message(client.app, host, {'type': 'inventory', **Inventory()})
    assert (await Get_State(client, path))['job_id'] == job_id
    async with client.app.state.pool.connection() as conn:
        job = await (await conn.execute('SELECT trigger, steps FROM jobs WHERE id = %s', (job_id,))).fetchone()
    assert job == {'trigger': 'reference',
                   'steps': [{'test': f'quality.{name}', 'params': {'engine': CONFIG['engine'], 'size': 100}}
                             for name in CONFIG['sets']]}
    runs = await Finish_Runs(client, host, job_id, 90)
    for run in runs.values():
        await Test_Held(client, run, True)
    await Finish_Job(client, host, job_id)
    state = await Get_State(client, path)
    assert state['status'] == 'passed' and state['baseline'] == runs and state['checked_at']
    for run in runs.values():
        await Test_Held(client, run, False)
    standings = (await client.get('/api/standings', params={'set': 'reasoning', 'host': host['id']})).json()
    assert all(row['family'] != 'reference-model' for row in standings['rows'])

    await Handle_Hello(client.app, host, Inventory(agent='agent-v2'))
    state = await Get_State(client, path)
    assert state['status'] == 'checking' and state['agent_version'] == 'agent-v2' and state['job_id'] != job_id
    earlier = await Add_TestRun(client.app.state.pool, family='earlier-run', host_id=host['id'])
    await Handle_Message(client.app, host, {'type': 'run.finish', 'run_id': earlier})
    await Test_Held(client, earlier, False)
    matching = await Finish_Runs(client, host, state['job_id'], 90)
    await Finish_Job(client, host, state['job_id'])
    state = await Get_State(client, path)
    assert state['status'] == 'passed' and state['baseline'] == runs
    for run in matching.values():
        await Test_Held(client, run, False)

    await Handle_Message(client.app, host, {'type': 'inventory', **Inventory(agent='agent-v2', engine='engine-v2')})
    state = await Get_State(client, path)
    assert state['status'] == 'checking' and state['engine_version'] == 'engine-v2'
    updated = await Finish_Runs(client, host, state['job_id'], 30, method='reference-v2')
    await Finish_Job(client, host, state['job_id'])
    state = await Get_State(client, path)
    assert state['status'] == 'passed' and state['baseline'] == updated


@pytest.mark.parametrize('same_score', [True, False])
async def test_mismatch_holds_other_runs_until_admin_accepts_latest_baseline(client, same_score):
    host, path = await Add_Host(client, f'reference-mismatch-{same_score}')
    state = (await client.put(path, json=CONFIG)).json()['reference_state']
    baseline = await Finish_Runs(client, host, state['job_id'], 90)
    await Finish_Job(client, host, state['job_id'])

    state = (await client.post(f'{path}/check')).json()['reference_state']
    updates = await Finish_Runs(client, host, state['job_id'], 90 if same_score else 60)
    if same_score:
        # Equal scores but different outcomes on 20 questions.
        async with client.app.state.pool.connection() as conn:
            await conn.execute(
                "UPDATE samples SET extra = jsonb_build_object('correct', seq >= 90) WHERE run_id = %s AND (seq < 10 OR seq >= 90)",
                (updates['reasoning'],))
    await Finish_Job(client, host, state['job_id'])
    state = await Get_State(client, path)
    assert state['status'] == 'held' and state['baseline'] == baseline
    assert 'reasoning:' in state['reason'] and ('80 of 100' if same_score else 'b better') in state['reason']
    ordinary = await Add_TestRun(client.app.state.pool, status='running', family='held-ordinary', host_id=host['id'])
    await Handle_Message(client.app, host, {'type': 'run.finish', 'run_id': ordinary})
    await Test_Held(client, ordinary, True)
    await Test_Held(client, updates['reasoning'], True)
    accepted = (await client.post(f'{path}/accept')).json()['reference_state']
    assert accepted['status'] == 'passed' and accepted['baseline'] == updates
    await Test_Held(client, ordinary, False)
    await Test_Held(client, updates['reasoning'], False)


async def test_failed_cancelled_and_interrupted_reference_jobs_hold_host(client):
    host, path = await Add_Host(client, 'reference-job-failure')
    state = (await client.put(path, json=CONFIG)).json()['reference_state']
    await Finish_Job(client, host, state['job_id'], 'failed', 'engine did not start')
    state = await Get_State(client, path)
    assert state['status'] == 'held' and 'engine did not start' in state['reason']
    assert (await client.post(f'{path}/accept')).status_code == 409

    state = (await client.post(f'{path}/check')).json()['reference_state']
    assert (await client.post(f"/api/jobs/{state['job_id']}/cancel")).status_code == 200
    assert (await Get_State(client, path))['reason'] == 'reference job cancelled'

    state = (await client.post(f'{path}/check')).json()['reference_state']
    async with client.app.state.pool.connection() as conn:
        await conn.execute("UPDATE jobs SET status = 'running' WHERE id = %s", (state['job_id'],))
    await Handle_Hello(client.app, host, Inventory())
    assert (await Get_State(client, path))['reason'] == 'reference job interrupted'
    await Finish_Runs(client, host, state['job_id'], 100)
    await Finish_Job(client, host, state['job_id'])
    assert (await Get_State(client, path))['status'] == 'passed'


async def test_reference_api_validation_and_disabling(client):
    _, path = await Add_Host(client, 'reference-validation-host')
    assert (await client.get(path)).json() == {'reference': None, 'reference_state': None}
    assert (await client.post(f'{path}/check')).status_code == 409
    for change in ({'engine': 'missing'}, {'engine': 'discovered-model'}, {'sets': []}, {'sets': ['gsm8k']},
                   {'sets': ['tools', 'tools']}, {'sets': [{}]}, {'size': 0}, {'size': 501}, {'size': True}, {'size': 1.5}):
        assert (await client.put(path, json={**CONFIG, **change})).status_code == 422
    assert (await client.put(path, json={'reference': []})).status_code == 422
    state = (await client.put(path, json={'reference': CONFIG})).json()['reference_state']
    assert (await client.put(path, json={'reference': None})).json() == {'reference': None, 'reference_state': None}
    jobs = (await client.get('/api/jobs?status=cancelled')).json()
    assert any(job['id'] == state['job_id'] for job in jobs)
