"""A dropped agent connection must not interrupt the job: the agent may still be carrying it out (its test tool outlives it). Real server, real WebSocket."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from websockets.asyncio.client import connect

from app import main, watchdog
from tests.helpers import Served


@pytest_asyncio.fixture
async def site(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '0.2')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    served = Served(main.Create_App())
    await served.Start()
    yield served
    await served.Stop()


async def Wait_Until(check, seconds=10):
    for _ in range(int(seconds * 10)):
        value = await check()
        if value:
            return value
        await asyncio.sleep(0.1)
    raise AssertionError('timed out')


async def Hello(ws, active=None, acknowledges=False):
    await ws.send(json.dumps({'type': 'hello', 'os': 'linux', 'arch': 'amd64', 'agent_version': 't', 'capabilities': ['endpoint'], 'hardware': {}, 'active_job_id': active, 'result_ack': acknowledges}))
    welcome = json.loads(await ws.recv())
    assert welcome['type'] == 'welcome' and welcome['result_ack'] is acknowledges
    assert json.loads(await ws.recv())['type'] == 'discovery.settings'


async def test_a_dropped_connection_leaves_the_job_running_and_a_reconnect_with_it_active_keeps_it(site):
    async with httpx.AsyncClient(base_url=site.url) as http:
        host = (await http.post('/api/hosts', json={'name': 'drop-1'})).json()
        url = site.url.replace('http', 'ws', 1) + '/ws/agent'
        headers = {'Authorization': f"Bearer {host['token']}"}
        ws = await connect(url, additional_headers=headers)
        await Hello(ws)
        job = (await http.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}]})).json()
        assert json.loads(await ws.recv())['type'] == 'job.start'
        await ws.close()   # the agent is restarted or loses its connection

        async def offline():
            return [h for h in (await http.get('/api/hosts')).json() if h['name'] == 'drop-1' and not h['online']]
        await Wait_Until(offline)
        await asyncio.sleep(1.5)   # several scheduler ticks
        jobs = [j for j in (await http.get('/api/jobs')).json() if j['host_id'] == host['id']]   # the database is shared with other tests
        assert [j['status'] for j in jobs if j['id'] == job['id']] == ['running'], 'a disconnect alone must not interrupt the job'
        assert not [j for j in jobs if j['trigger'] == 'resume'], 'and no resume may be queued yet'

        ws = await connect(url, additional_headers=headers)
        await Hello(ws, active=job['id'])   # the restarted agent adopted its tool and says it still holds the job
        await asyncio.sleep(1.0)
        assert [j['status'] for j in (await http.get('/api/jobs')).json() if j['id'] == job['id']] == ['running']
        await ws.send(json.dumps({'type': 'job.finish', 'job_id': job['id'], 'status': 'done'}))

        async def done():
            return [j for j in (await http.get('/api/jobs')).json() if j['id'] == job['id'] and j['status'] == 'done']
        await Wait_Until(done)
        await ws.close()


@pytest.mark.parametrize('still_running', [False, True])
async def test_late_results_restore_interrupted_work_and_replay_once(site, still_running):
    async with httpx.AsyncClient(base_url=site.url) as http:
        host = (await http.post('/api/hosts', json={'name': f'late-{still_running}'})).json()
        url = site.url.replace('http', 'ws', 1) + '/ws/agent'
        headers = {'Authorization': f"Bearer {host['token']}"}
        run_id = str(uuid4())
        async with connect(url, additional_headers=headers) as ws:
            await Hello(ws, acknowledges=True)
            await ws.send(json.dumps({'type': 'results.ready'}))
            job = (await http.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}]})).json()
            assert json.loads(await ws.recv())['type'] == 'job.start'
            start = {'type': 'run.start', 'delivery_id': 'start', 'run_id': run_id, 'job_id': job['id'], 'run': {'kind': 'speed'}}
            sample = {'type': 'run.samples', 'delivery_id': 'first', 'run_id': run_id, 'samples': [{'seq': 0, 'decode_tps': 50}]}
            await Send_Result(ws, start)
            await Send_Result(ws, sample)

        async def offline():
            return not site.app.state.agents.Is_Connected(host['id'])
        await Wait_Until(offline)
        await watchdog.Check_Hosts(site.app, now=datetime.now(timezone.utc) + timedelta(days=1))
        assert (await http.get(f'/api/runs/{run_id}')).json()['run']['status'] == 'interrupted'

        async def jobs_for_host():
            return [j for j in (await http.get('/api/jobs')).json() if j['host_id'] == host['id']]

        before = {j['trigger']: j['status'] for j in await jobs_for_host()}
        assert before == {'manual': 'interrupted', 'resume': 'queued'}
        finish_run = {'type': 'run.finish', 'delivery_id': 'run-finish', 'run_id': run_id, 'status': 'complete'}
        finish_job = {'type': 'job.finish', 'delivery_id': 'job-finish', 'job_id': job['id'], 'status': 'done'}
        async with connect(url, additional_headers=headers) as ws:
            await Hello(ws, active=job['id'] if still_running else None, acknowledges=True)
            expected = 'running' if still_running else 'interrupted'
            assert (await http.get(f'/api/runs/{run_id}')).json()['run']['status'] == expected
            assert not site.app.state.agents.Is_Online(host['id'])
            await Send_Result(ws, {**start, 'delivery_id': 'same-run'})
            await Send_Result(ws, sample)
            await Send_Result(ws, {**sample, 'delivery_id': 'same-sample'})
            await Send_Result(ws, {'type': 'run.samples', 'delivery_id': 'second', 'run_id': run_id, 'samples': [{'seq': 1, 'decode_tps': 60}]})
            await Send_Result(ws, finish_run)
            await Send_Result(ws, finish_job)
            run = (await http.get(f'/api/runs/{run_id}')).json()
            finished = {j['trigger']: j for j in await jobs_for_host()}
            assert finished['manual']['status'] == 'done'
            assert finished['resume']['status'] == 'skipped'
            assert run['run']['status'] == 'complete'
            assert sorted(s['seq'] for s in run['samples']) == [0, 1]
            await ws.send(json.dumps({'type': 'results.ready'}))

        async with connect(url, additional_headers=headers) as ws:
            await Hello(ws, acknowledges=True)
            await Send_Result(ws, finish_run)
            await Send_Result(ws, finish_job)
            await ws.send(json.dumps({'type': 'results.ready'}))
            assert (await http.get(f'/api/runs/{run_id}')).json() == run
            assert {j['trigger']: j for j in await jobs_for_host()} == finished

        async with site.app.state.pool.connection() as conn:
            events = await (await conn.execute(
                """SELECT type, count(*) AS count FROM events
                   WHERE host_id = %s AND (run_id = %s OR payload->>'job_id' = %s)
                   GROUP BY type""", (host['id'], run_id, job['id']))).fetchall()
        seen = {e['type']: e['count'] for e in events}
        assert (seen['run.started'], seen['run.progress'], seen['run.finished'], seen['job.finished']) == (1, 2, 1, 1)


async def Send_Result(ws, message):
    await ws.send(json.dumps(message))
    assert json.loads(await ws.recv()) == {'type': 'result.ack', 'delivery_id': message['delivery_id']}
