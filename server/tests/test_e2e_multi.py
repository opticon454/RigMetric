"""Two fake engines, one real agent: speed.multi runs both targets simultaneously."""
import asyncio
import uuid
import json
import os
import pathlib
import shutil
import signal
import subprocess
import time

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from app import main
from tests.helpers import Served

AGENT_DIR = pathlib.Path(__file__).resolve().parents[2] / 'agent'
GO = shutil.which('go') or str(pathlib.Path.home() / '.local/go/bin/go')


@pytest.fixture(scope='session')
def agent_binary(tmp_path_factory):
    explicit = os.environ.get('RIGMETRIC_AGENT_BIN')
    if explicit:
        return explicit
    if not pathlib.Path(GO).exists():
        pytest.skip('Go is not installed and RIGMETRIC_AGENT_BIN is not set')
    out = tmp_path_factory.mktemp('bin') / 'rigmetric-agent'
    subprocess.run([GO, 'build', '-o', str(out), './cmd/rigmetric-agent'], cwd=AGENT_DIR, check=True)
    return str(out)


def Make_FakeEngine(model_id):
    engine = FastAPI()
    engine.state.calls = 0

    @engine.get('/v1/models')
    async def models():
        return {'data': [{'id': model_id}]}

    @engine.post('/v1/chat/completions')
    async def chat(request: Request):
        body = await request.json()
        engine.state.calls += 1
        prompt = body['messages'][0]['content']
        n = body.get('max_tokens', 8)
        if body.get('stream') is False:
            import re
            m = re.search(r'What is (\d+) plus 1\?', prompt)
            text = f'Answer: {int(m.group(1)) + 1}' if m else 'B'
            return {'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': len(prompt) // 4, 'completion_tokens': 4}}

        async def stream():
            await asyncio.sleep(0.02)
            for _ in range(n):
                yield 'data: {"choices":[{"delta":{"content":"x"}}]}\n\n'
                await asyncio.sleep(0.03)
            yield 'data: ' + json.dumps({'choices': [], 'usage': {'prompt_tokens': len(prompt) // 4 + 8, 'completion_tokens': n}}) + '\n\n'
            yield 'data: [DONE]\n\n'
        return StreamingResponse(stream(), media_type='text/event-stream')
    return engine


@pytest_asyncio.fixture
async def stack(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '0.3')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    api, e1, e2 = Served(main.Create_App()), Served(Make_FakeEngine('alpha-q4')), Served(Make_FakeEngine('beta-q8'))
    await api.Start()
    await e1.Start()
    await e2.Start()
    yield api, e1, e2
    await e2.Stop()
    await e1.Stop()
    await api.Stop()


def Start_Agent(binary, api, engines, token, tmp_path, name):
    config = tmp_path / f'{name}.json'
    config.write_text(json.dumps({'server': api.url, 'spool_dir': str(tmp_path / f'spool-{name}'), 'telemetry_interval_seconds': 1,
                                  'engines': [{'name': 'alpha', 'base_url': engines[0].url, 'model': 'alpha-q4', 'engine': 'FakeEngine', 'family': 'multi',
                                               'quantisation': 'Q4', 'gpu_mode': 'a5000', 'tags': ['Coding']},
                                              {'name': 'beta', 'base_url': engines[1].url, 'model': 'beta-q8', 'engine': 'FakeEngine', 'family': 'multi',
                                               'quantisation': 'Q8', 'gpu_mode': 'a5000', 'tags': ['Coding']}]}))
    return subprocess.Popen([binary, '--config', str(config), 'run'],
                             env={**os.environ, 'RIGMETRIC_AGENT_TOKEN': token}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


async def Wait_For(check, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        value = await check()
        if value:
            return value
        await asyncio.sleep(0.2)
    raise AssertionError('timed out waiting for the condition')


async def test_speed_multi_runs_two_targets_overlapping_in_one_group(stack, agent_binary, tmp_path):
    api, e1, e2 = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=10) as http:
        name = f'e2e-multi-{uuid.uuid4().hex[:6]}'   # unique: another test file also creates hosts
        host = (await http.post('/api/hosts', json={'name': name})).json()
        agent = Start_Agent(agent_binary, api, [e1, e2], host['token'], tmp_path, 'multi')
        try:
            async def online():
                return [h for h in (await http.get('/api/hosts')).json() if h['name'] == name and h['online']]
            await Wait_For(online)
            plan = (await http.post('/api/plans', json={'name': 'multi', 'steps': [{
                'test': 'speed.multi', 'params': {'targets': [
                    {'base_url': e1.url, 'model': 'alpha-q4', 'engine': 'alpha', 'quantisation': 'Q4', 'gpu_mode': 'a5000'},
                    {'base_url': e2.url, 'model': 'beta-q8', 'engine': 'beta', 'quantisation': 'Q8', 'gpu_mode': 'a5000'}],
                    'prompt_tokens': 300, 'output_tokens': 16, 'runs': 2, 'warmup': 0}}]})).json()
            job = (await http.post('/api/jobs', json={'host_id': host['id'], 'plan_id': plan['id']})).json()

            async def finished():
                return [j for j in (await http.get('/api/jobs?status=done,failed')).json() if j['id'] == job['id']]
            done = (await Wait_For(finished))[0]
            assert done['status'] == 'done', done.get('reason', '')
            runs = (await http.get('/api/runs?family=multi&sort=started_at&dir=asc')).json()['runs']
            assert len(runs) == 2
            r1, r2 = runs[0], runs[1]
            d1 = (await http.get(f"/api/runs/{r1['id']}")).json()
            d2 = (await http.get(f"/api/runs/{r2['id']}")).json()
            for detail in (d1, d2):
                assert detail['run']['settings']['concurrency']['models'] == 2
                assert detail['run']['settings']['concurrency']['group_id'] is not None
                peers = detail['run']['settings']['concurrency'].get('peers', [])
                assert len(peers) == 1
            g1 = d1['run']['settings']['concurrency']['group_id']
            g2 = d2['run']['settings']['concurrency']['group_id']
            assert g1 == g2
            s1, s2 = r1['started_at'], r2['started_at']
            f1, f2 = r1['finished_at'], r2['finished_at']
            assert s1 < f2 and s2 < f1, 'the two runs must overlap in time'
            engines_seen = {r1['engine'], r2['engine']}
            assert engines_seen == {'FakeEngine'}
        finally:
            agent.send_signal(signal.SIGTERM)
            agent.wait(timeout=10)


async def test_tradeoff_excludes_shared_by_default_includes_with_flag(stack, agent_binary, tmp_path):
    api, e1, e2 = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=10) as http:
        host = (await http.post('/api/hosts', json={'name': 'multi-tradeoff'})).json()
        agent = Start_Agent(agent_binary, api, [e1, e2], host['token'], tmp_path, 'tradeoff')
        try:
            async def online():
                return [h for h in (await http.get('/api/hosts')).json() if h['name'] == 'multi-tradeoff' and h['online']]
            await Wait_For(online)
            plan = (await http.post('/api/plans', json={'name': 'tfo', 'steps': [{
                'test': 'speed.multi', 'params': {'targets': [
                    {'base_url': e1.url, 'model': 'alpha-q4', 'engine': 'alpha', 'quantisation': 'Q4', 'gpu_mode': 'a5000'},
                    {'base_url': e2.url, 'model': 'beta-q8', 'engine': 'beta', 'quantisation': 'Q8', 'gpu_mode': 'a5000'}],
                    'prompt_tokens': 300, 'output_tokens': 16, 'runs': 2, 'warmup': 0}}]})).json()
            job = (await http.post('/api/jobs', json={'host_id': host['id'], 'plan_id': plan['id']})).json()

            async def finished():
                return [j for j in (await http.get('/api/jobs?status=done,failed')).json() if j['id'] == job['id']]
            await Wait_For(finished)
            data = (await http.get('/api/dashboards/tradeoff?host=multi-tradeoff')).json()
            assert data['shared_excluded'] == 2
            assert not any(p['family'] in ('multi',) for p in data['points'] + data['unscored'])
            data_inc = (await http.get('/api/dashboards/tradeoff?host=multi-tradeoff&include_shared=true')).json()
            families = {p['family'] for p in data_inc['points'] + data_inc['unscored']}
            assert 'multi' in families
        finally:
            agent.send_signal(signal.SIGTERM)
            agent.wait(timeout=10)


async def test_runs_shared_filter_lists_or_excludes(stack, agent_binary, tmp_path):
    api, e1, e2 = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=10) as http:
        host = (await http.post('/api/hosts', json={'name': 'multi-filter'})).json()
        agent = Start_Agent(agent_binary, api, [e1, e2], host['token'], tmp_path, 'filter')
        try:
            async def online():
                return [h for h in (await http.get('/api/hosts')).json() if h['name'] == 'multi-filter' and h['online']]
            await Wait_For(online)
            plan = (await http.post('/api/plans', json={'name': 'flt', 'steps': [{
                'test': 'speed.multi', 'params': {'targets': [
                    {'base_url': e1.url, 'model': 'alpha-q4', 'engine': 'alpha', 'quantisation': 'Q4', 'gpu_mode': 'a5000'},
                    {'base_url': e2.url, 'model': 'beta-q8', 'engine': 'beta', 'quantisation': 'Q8', 'gpu_mode': 'a5000'}],
                    'prompt_tokens': 300, 'output_tokens': 16, 'runs': 2, 'warmup': 0}}]})).json()
            job = (await http.post('/api/jobs', json={'host_id': host['id'], 'plan_id': plan['id']})).json()

            async def finished():
                return [j for j in (await http.get('/api/jobs?status=done,failed')).json() if j['id'] == job['id']]
            await Wait_For(finished)
            shared = (await http.get('/api/runs?shared=shared&family=multi&host=multi-filter')).json()['runs']
            assert len(shared) == 2
            solo = (await http.get('/api/runs?shared=solo&family=multi&host=multi-filter')).json()['runs']
            assert len(solo) == 0
        finally:
            agent.send_signal(signal.SIGTERM)
            agent.wait(timeout=10)


async def test_single_target_is_rejected(stack):
    api, e1, _ = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=10) as http:
        host = (await http.post('/api/hosts', json={'name': 'multi-single'})).json()
        steps = [{'test': 'speed.multi', 'params': {'targets': [
            {'base_url': e1.url, 'model': 'alpha-q4', 'engine': 'alpha'}]}}]
        plan = await http.post('/api/plans', json={'name': 'single', 'steps': steps})
        assert plan.status_code == 422 and 'at least two targets' in plan.text
        job = await http.post('/api/jobs', json={'host_id': host['id'], 'steps': steps})
        assert job.status_code == 422
        assert (await http.get('/api/jobs', params={'host_id': host['id']})).json() == []
