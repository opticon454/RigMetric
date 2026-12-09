"""The real Go agent binary against the real server and a fake OpenAI-compatible engine."""
import asyncio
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
from tests.conftest import New_TestDatabase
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


def Answer_Probe(messages):
    last = [m['content'] for m in messages if m['role'] == 'user'][-1]
    system = next((m['content'] for m in messages if m['role'] == 'system'), '')
    if 'READY' in last:
        return {'content': 'READY'}
    if 'PINEAPPLE' in system:
        return {'content': 'PINEAPPLE'}
    if any('HELIOTROPE' in (m.get('content') or '') for m in messages):
        return {'content': 'HELIOTROPE'}
    if any(m['role'] == 'tool' for m in messages):
        return {'content': 'It is 17 degrees and clear.'}
    if 'weather in Lyon' in last:
        return {'content': '', 'tool_calls': [{'id': 'c1', 'type': 'function', 'function': {'name': 'lookup_weather', 'arguments': '{"city": "Lyon"}'}}]}
    return None


def Make_FakeEngine():
    engine = FastAPI()
    engine.state.calls = 0

    @engine.get('/v1/models')
    async def models():
        return {'data': [{'id': 'fake'}]}

    @engine.post('/v1/chat/completions')
    async def chat(request: Request):
        body = await request.json()
        engine.state.calls += 1
        messages = body['messages']
        prompt = messages[-1]['content'] or ''
        n = body.get('max_tokens', 8)
        if body.get('stream') is False:   # the template check's probes get the replies a well-formatted model gives; questions get a readable answer
            message = Answer_Probe(messages) or {'content': 'Working.\nAnswer: 0'}
            return {'choices': [{'message': message, 'finish_reason': 'tool_calls' if message.get('tool_calls') else 'stop'}],
                    'usage': {'prompt_tokens': len(prompt) // 4, 'completion_tokens': 4}}

        async def stream():
            await asyncio.sleep(0.02)
            for _ in range(n):
                yield 'data: {"choices":[{"delta":{"content":"x"}}]}\n\n'
                await asyncio.sleep(0.03)   # slow enough that a run outlasts the 1 s telemetry tick
            yield 'data: ' + json.dumps({'choices': [], 'usage': {'prompt_tokens': len(prompt) // 4 + 8, 'completion_tokens': n}}) + '\n\n'
            yield 'data: [DONE]\n\n'
        return StreamingResponse(stream(), media_type='text/event-stream')
    return engine


@pytest_asyncio.fixture(scope='module')
async def database_url():
    # Other tests populate the session database with synthetic method IDs that would win the version selection.
    async with New_TestDatabase() as url:
        yield url


@pytest_asyncio.fixture
async def stack(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '0.3')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    api, fake = Served(main.Create_App()), Served(Make_FakeEngine())
    await api.Start()
    await fake.Start()
    yield api, fake
    await fake.Stop()
    await api.Stop()


def Start_Agent(binary, api, fake, token, tmp_path, name):
    config = tmp_path / f'{name}.json'
    config.write_text(json.dumps({'server': api.url, 'spool_dir': str(tmp_path / f'spool-{name}'), 'telemetry_interval_seconds': 1,
                                  'cache_dir': str(tmp_path / f'cache-{name}'),
                                  'engines': [{'name': 'fake', 'base_url': fake.url, 'model': 'fake', 'engine': 'FakeEngine', 'family': f'e2e-{name}',
                                               'quantisation': 'Q4', 'gpu_mode': 'a5000', 'tags': ['Coding']}]}))
    return subprocess.Popen([binary, '--config', str(config), 'run'], env={**os.environ, 'RIGMETRIC_AGENT_TOKEN': token}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


async def Wait_For(check, seconds=30, description=None):
    end = time.time() + seconds
    while time.time() < end:
        value = await check()
        if value:
            return value
        await asyncio.sleep(0.2)
    raise AssertionError(f'timed out waiting for {description or "condition"}')


async def test_agent_runs_a_plan_and_everything_arrives_live(stack, agent_binary, tmp_path):
    api, fake = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=10) as http:
        host = (await http.post('/api/hosts', json={'name': 'e2e-host'})).json()
        agent = Start_Agent(agent_binary, api, fake, host['token'], tmp_path, 'plan')
        try:
            async def online():
                return [h for h in (await http.get('/api/hosts')).json() if h['name'] == 'e2e-host' and h['online'] and 'agent' in (h['hardware'] or {})]
            hosts = await Wait_For(online)
            assert hosts[0]['hardware']['agent']['capabilities'][:3] == ['endpoint', 'speed', 'load'] and hosts[0]['os'] == 'linux'
            plan = (await http.post('/api/plans', json={'name': 'e2e', 'steps': [
                {'test': 'speed.short', 'params': {'prompt_tokens': 300, 'output_tokens': 16, 'runs': 3, 'warmup': 1}},
                {'test': 'load.concurrency', 'params': {'concurrency': [1, 2], 'requests': 4, 'output_tokens': 8, 'warmup': 0}},
                {'test': 'load.coldstart'}]})).json()   # no start and stop commands on the test engine: the step must fail loudly
            job = (await http.post('/api/jobs', json={'host_id': host['id'], 'plan_id': plan['id']})).json()

            async def finished():
                return [j for j in (await http.get('/api/jobs?status=done,failed')).json() if j['id'] == job['id']]
            done = (await Wait_For(finished))[0]
            # the third step cannot run on this agent yet: the job must fail loudly and say which step
            assert done['status'] == 'failed' and 'step 3' in done['reason'] and 'unsupported' in done['reason'] and 'start_cmd' in done['reason']
            runs = (await http.get('/api/runs?family=e2e-plan&sort=started_at&dir=asc')).json()['runs']
            assert [r['kind'] for r in runs] == ['speed', 'load', 'load'] and all(r['status'] == 'complete' for r in runs)
            speed = (await http.get(f"/api/runs/{runs[0]['id']}")).json()
            assert speed['stats']['decode_tps']['count'] == 3 and speed['stats']['ttft_ms']['p50'] > 0
            assert 291 <= speed['run']['prompt_tokens'] <= 309   # the measured prompt length is within 3% of the 300 requested
            assert speed['run']['host_name'] == 'e2e-host' and speed['run']['tags'] == ['Coding']
            assert len([s for s in speed['samples'] if s['phase'] == 'warmup']) == 1
            load = (await http.get(f"/api/runs/{runs[2]['id']}")).json()
            assert load['run']['summary']['concurrency'] == 2 and load['run']['summary']['output_token_throughput'] > 0 and load['stats']['latency_ms']['count'] == 4
            tel = (await http.get(f"/api/runs/{runs[0]['id']}/telemetry")).json()
            assert tel['total'] > 0   # the agent sampled the machine while the run was active, tagged with the run id
            # the run shows on the trade-off dashboard's data source once quality exists; here it must at least be listed as unscored
            data = (await http.get('/api/dashboards/tradeoff?host=e2e-host')).json()
            assert any(p['family'] == 'e2e-plan' for p in data['unscored'])
        finally:
            agent.send_signal(signal.SIGTERM)
            agent.wait(timeout=10)


async def test_killed_agent_is_detected_and_the_job_resumes_after_restart(stack, agent_binary, tmp_path):
    api, fake = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=10) as http:
        host = (await http.post('/api/hosts', json={'name': 'e2e-crash'})).json()
        first = Start_Agent(agent_binary, api, fake, host['token'], tmp_path, 'crash')
        second = None
        try:
            async def online():
                return [h for h in (await http.get('/api/hosts')).json() if h['name'] == 'e2e-crash' and h['online']]
            await Wait_For(online, 60, 'host e2e-crash to be online')
            plan = (await http.post('/api/plans', json={'name': 'crash', 'steps': [
                {'test': 'speed.short', 'params': {'prompt_tokens': 100, 'output_tokens': 4, 'runs': 1, 'warmup': 0}},
                {'test': 'load.concurrency', 'params': {'concurrency': [1], 'requests': 400, 'output_tokens': 4, 'warmup': 0}}]})).json()
            job = (await http.post('/api/jobs', json={'host_id': host['id'], 'plan_id': plan['id']})).json()

            async def in_second_step():
                return [j for j in (await http.get('/api/jobs?status=running')).json() if j['id'] == job['id'] and j['progress'].get('step_index') == 1]
            await Wait_For(in_second_step)

            async def load_run_exists():
                return (await http.get('/api/runs?family=e2e-crash&kind=load&status=running')).json()['runs']
            await Wait_For(load_run_exists)   # the run is created after the prompt is calibrated; kill only once it exists
            first.kill()   # power loss: no goodbye, no cleanup
            first.wait()
            second = Start_Agent(agent_binary, api, fake, host['token'], tmp_path, 'crash')

            async def interrupted():
                return [j for j in (await http.get('/api/jobs?status=interrupted')).json() if j['id'] == job['id']]
            lost = (await Wait_For(interrupted))[0]
            assert 'restarted' in lost['reason']
            stuck = [r for r in (await http.get('/api/runs?family=e2e-crash&kind=load')).json()['runs']]
            assert stuck and stuck[0]['status'] == 'interrupted'   # the half-finished run is marked, not left "running" forever

            async def resumed():
                return [j for j in (await http.get('/api/jobs')).json() if j['trigger'] == 'resume' and j['host_id'] == host['id']]
            again = (await Wait_For(resumed))[0]
            assert [s['test'] for s in again['steps']] == ['load.concurrency']   # resumes at the unfinished step, not from the start
        finally:
            for p in (first, second):
                if p and p.poll() is None:
                    p.send_signal(signal.SIGTERM)
                    p.wait(timeout=10)


async def test_quality_sets_run_through_the_agent_and_score_on_the_dashboard(stack, agent_binary, tmp_path):
    api, fake = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=10) as http:
        host = (await http.post('/api/hosts', json={'name': 'e2e-quality'})).json()
        agent = Start_Agent(agent_binary, api, fake, host['token'], tmp_path, 'quality')
        try:
            async def online():
                return [h for h in (await http.get('/api/hosts')).json() if h['name'] == 'e2e-quality' and h['online']]
            await Wait_For(online)
            plan = (await http.post('/api/plans', json={'name': 'q', 'steps': [
                {'test': 'speed.short', 'params': {'prompt_tokens': 200, 'output_tokens': 8, 'runs': 2, 'warmup': 0}},
                {'test': 'quality.reasoning', 'params': {'size': 12}}, {'test': 'quality.instructions', 'params': {'size': 6}}]})).json()
            job = (await http.post('/api/jobs', json={'host_id': host['id'], 'plan_id': plan['id']})).json()

            async def finished():
                return [j for j in (await http.get('/api/jobs?status=done,failed')).json() if j['id'] == job['id']]
            done = (await Wait_For(finished, 60))[0]
            assert done['status'] == 'done', done['reason']
            runs = (await http.get('/api/runs?family=e2e-quality&kind=quality&sort=started_at&dir=asc')).json()['runs']
            assert len(runs) == 2 and all(r['status'] == 'complete' and not r['legacy'] for r in runs)
            detail = (await http.get(f"/api/runs/{runs[0]['id']}")).json()
            score = detail['quality'][0]
            assert score['set_name'] == 'reasoning' and score['total'] == 12 and len(detail['samples']) == 12
            assert detail['run']['settings']['seed'] == 20261127 and detail['run']['settings']['template_check']['ok'] is True
            assert detail['run']['settings']['thinking'] == 'off' and len(detail['run']['summary']['method_id']) == 32
            speed = (await http.get('/api/runs?family=e2e-quality&kind=speed')).json()['runs'][0]
            assert speed['status'] == 'complete' and not speed['legacy']   # every sample generated exactly the 8 tokens asked for
            # speed (one run) and two quality sets (two runs) combine into one scored point, each set on its own test version
            data = (await http.get('/api/dashboards/tradeoff?host=e2e-quality')).json()
            point = [p for p in data['points'] if p['family'] == 'e2e-quality']
            second = (await http.get(f"/api/runs/{runs[1]['id']}")).json()['quality'][0]
            assert len(point) == 1 and abs(point[0]['quality'] - (score['percent'] + second['percent']) / 2) < 1e-9
            assert set(data['methods']) == {'reasoning', 'instructions'} and data['thinking'] == 'off'

            reference_path = f"/api/hosts/{host['id']}/reference"
            configured = await http.put(reference_path, json={'engine': 'fake', 'sets': ['reasoning', 'instructions'], 'size': 6})
            assert configured.status_code == 200
            assert configured.json()['reference_state']['status'] == 'checking'

            async def reference_finished():
                state = (await http.get(reference_path)).json()['reference_state']
                return state if state['status'] != 'checking' else None

            checked = await Wait_For(reference_finished)
            assert checked['status'] == 'passed', checked['reason']
            assert set(checked['baseline']) == {'reasoning', 'instructions'}
            for run_id in checked['baseline'].values():
                run = (await http.get(f'/api/runs/{run_id}')).json()['run']
                assert run['status'] == 'complete' and not run['held']

        finally:
            agent.send_signal(signal.SIGTERM)
            agent.wait(timeout=10)


async def test_agent_finishes_and_starts_steps_while_the_server_is_down(stack, agent_binary, tmp_path):
    api, fake = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=10) as http:
        host = (await http.post('/api/hosts', json={'name': 'e2e-offline'})).json()
        agent = Start_Agent(agent_binary, api, fake, host['token'], tmp_path, 'offline')
        try:
            job = (await http.post('/api/jobs', json={'host_id': host['id'], 'steps': [
                {'test': 'speed.short', 'params': {'prompt_tokens': 100, 'output_tokens': 160, 'runs': 1, 'warmup': 0}},
                {'test': 'speed.short', 'params': {'prompt_tokens': 100, 'output_tokens': 4, 'runs': 2, 'warmup': 0}},
            ]})).json()

            async def running():
                return (await http.get('/api/runs?family=e2e-offline&status=running')).json()['runs']
            first = (await Wait_For(running))[0]
            spool = tmp_path / 'spool-offline' / 'outbox.jsonl'

            async def finished_on_disk():
                try:
                    raw = spool.read_text()
                except FileNotFoundError:
                    return None
                records = [json.loads(line) for line in raw.rpartition('\n')[0].splitlines()]
                if records and records[-1]['type'] == 'job.finish':
                    return records

            await api.Stop()
            try:
                queued = await Wait_For(finished_on_disk)
                assert [m['progress']['step_index'] for m in queued if m['type'] == 'job.progress'] == [1]
                second_start = [m for m in queued if m['type'] == 'run.start']
                assert len(second_start) == 1 and second_start[0]['job_id'] == job['id']
                assert [m['status'] for m in queued if m['type'] == 'run.finish'] == ['complete', 'complete']
            finally:
                api.app = main.Create_App()
                await api.Start()

            async def done():
                return [j for j in (await http.get('/api/jobs?status=done')).json() if j['id'] == job['id']]
            await Wait_For(done)
            runs = (await http.get('/api/runs?family=e2e-offline&sort=started_at&dir=asc')).json()['runs']
            assert [r['id'] for r in runs] == [first['id'], second_start[0]['run_id']]
            assert [r['status'] for r in runs] == ['complete', 'complete']
            details = [(await http.get(f"/api/runs/{run['id']}")).json() for run in runs]
            assert [len(d['samples']) for d in details] == [1, 2]

            async def drained():
                return not spool.exists()
            await Wait_For(drained)
        finally:
            agent.send_signal(signal.SIGTERM)
            agent.wait(timeout=10)
