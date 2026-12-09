"""The real cloud agent against a real server and local, protocol-specific fake providers."""
import asyncio
import json
import os
import subprocess

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from tests.helpers import Served
from tests.test_cloud_providers import Make_Provider, client, site  # noqa: F401
from tests.test_e2e_agent import agent_binary  # noqa: F401


@pytest.mark.parametrize('kind', ['openai', 'azure-openai', 'anthropic', 'openai-responses'])
async def test_real_cloud_agent_receives_credentials_is_authorised_and_records_usage(site, client, agent_binary, tmp_path, kind):
    fake = FastAPI()
    calls = []

    @fake.post('/{path:path}')
    async def Respond(request: Request, path: str):
        body = await request.json()
        calls.append(body)
        if kind == 'anthropic':
            assert request.headers.get('x-api-key') == 'example-in-memory-provider-key'
            assert path == 'v1/messages' and request.headers.get('anthropic-version')
            usage = {'input_tokens': 20, 'cache_read_input_tokens': 5, 'output_tokens': 2}
            frames = [{'type': 'message_start', 'message': {'usage': {**usage, 'output_tokens': 0}}},
                      {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': 'ok'}},
                      {'type': 'message_delta', 'usage': {'output_tokens': 2}}, {'type': 'message_stop'}]
        elif kind == 'openai-responses':
            assert request.headers.get('authorization') == 'Bearer example-in-memory-provider-key'
            assert path == 'v1/responses' and 'input' in body and 'messages' not in body
            frames = [{'type': 'response.output_text.delta', 'delta': 'ok'},
                      {'type': 'response.completed', 'response': {'usage': {'input_tokens': 25, 'output_tokens': 2, 'input_tokens_details': {'cached_tokens': 5}}}}]
        else:
            if kind == 'azure-openai':
                assert request.headers.get('api-key') == 'example-in-memory-provider-key'
                assert path == 'openai/deployments/example/chat/completions' and request.query_params.get('api-version')
            else:
                assert request.headers.get('authorization') == 'Bearer example-in-memory-provider-key'
                assert path == 'v1/chat/completions'
            frames = [{'choices': [{'delta': {'content': 'ok'}}]}, {'choices': [], 'usage': {'prompt_tokens': 25, 'completion_tokens': 2, 'prompt_tokens_details': {'cached_tokens': 5}}}]

        async def Stream():
            for frame in frames:
                yield 'data: ' + json.dumps(frame) + '\n\n'
                await asyncio.sleep(0.002)
            if kind in ('openai', 'azure-openai'):
                yield 'data: [DONE]\n\n'
        return StreamingResponse(Stream(), media_type='text/event-stream')

    upstream = Served(fake)
    await upstream.Start()
    process = None
    try:
        base = upstream.url + ('/openai/deployments/example?api-version=2024-10-21' if kind == 'azure-openai' else '/v1')
        provider_id = await Make_Provider(client, kind=kind, base_url=base,
                                          models=[{'model': 'example', 'label': 'Example E2E', 'input_price': '1', 'output_price': '2', 'cached_input_price': '0.25'}])
        await client.put('/api/cloud-providers/' + provider_id + '/key', json={'key': 'example-in-memory-provider-key'})
        host = (await client.post('/api/hosts', json={'name': 'cloud-e2e-' + kind})).json()
        config = tmp_path / 'agent.json'
        config.write_text(json.dumps({'cloud': True, 'server': site.url, 'cache_dir': str(tmp_path / 'cache'), 'spool_dir': str(tmp_path / 'spool'), 'engines': []}))
        log_path = tmp_path / 'agent.log'
        with log_path.open('w') as output:
            process = subprocess.Popen([agent_binary, '--config', str(config), 'run'], env={**os.environ, 'RIGMETRIC_AGENT_TOKEN': host['token']}, stdout=output, stderr=output)
        engine = None
        for _ in range(200):
            current = next(h for h in (await client.get('/api/hosts')).json() if h['id'] == host['id'])
            engine = next((e for e in current['hardware'].get('agent', {}).get('engines', []) if e.get('provider_id') == provider_id), None)
            if engine:
                break
            assert process.poll() is None, log_path.read_text()
            await asyncio.sleep(0.05)
        assert engine and current['profile']['cloud'] and not current['hardware'].get('gpus'), log_path.read_text()
        body = {'host_id': host['id'], 'steps': [{'test': 'speed.short', 'params': {'engine': engine['name'], 'prompt_tokens': 32, 'output_tokens': 2, 'runs': 1, 'warmup': 0}}], 'cloud_confirmed': True}
        response = await client.post('/api/jobs', json=body)
        assert response.status_code == 201, response.text
        job_id = response.json()['id']
        from app.scheduler import Tick
        for _ in range(300):
            await Tick(site.app)
            job = next(j for j in (await client.get('/api/jobs')).json() if j['id'] == job_id)
            if job['status'] not in ('queued', 'running'):
                break
            await asyncio.sleep(0.05)
        assert job['status'] == 'done', (job, log_path.read_text())
        async with site.app.state.pool.connection() as conn:
            run = await (await conn.execute('SELECT * FROM runs WHERE job_id = %s', (job_id,))).fetchone()
            ledger = await (await conn.execute('SELECT * FROM cloud_spend WHERE job_id = %s', (job_id,))).fetchall()
        assert run['gpu_mode'] == 'cloud' and run['hardware'] == {} and run['status'] == 'complete'
        assert run['summary']['cost']['requests'] == len(calls) == len(ledger)
        assert run['summary']['cost']['input_tokens'] == 25 * len(calls) and run['summary']['cost']['output_tokens'] == 2 * len(calls)
        assert float(run['summary']['cost']['usd']) == pytest.approx(len(calls) * 0.00002525)
        assert all(s['settled'] and not s['active'] for s in ledger)
        assert 'example-in-memory-provider-key' not in json.dumps([run, ledger], default=str)
        assert 'example-in-memory-provider-key' not in config.read_text() + log_path.read_text()
        before_test = len(calls)
        connection = await client.post('/api/cloud-providers/' + provider_id + '/test')
        assert connection.status_code == 200, connection.text
        for _ in range(100):
            await Tick(site.app)
            result = (await client.get('/api/cloud-providers/' + provider_id + '/test/' + connection.json()['job_id'])).json()
            if result['status'] not in ('queued', 'running'):
                break
            await asyncio.sleep(0.05)
        assert result['success'] and result['status_code'] == 200 and result['latency_ms'] is not None, result
        assert len(calls) == before_test + 1   # no calibration or warm-up in a connection test
    finally:
        if process:
            process.terminate()
            try:
                await asyncio.to_thread(process.wait, timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                await asyncio.to_thread(process.wait)
        await upstream.Stop()
