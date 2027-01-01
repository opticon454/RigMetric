import asyncio
import json
import socket

import httpx
from psycopg.types.json import Jsonb
import pytest_asyncio
import uvicorn
from mcp import Client

from app import main
from app.agent_ws import Mark_Interrupted
from tests.helpers import Add_TestRun, Add_TestTelemetry


@pytest_asyncio.fixture
async def server(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '600')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    app = main.Create_App()
    srv = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='warning'))
    task = asyncio.create_task(srv.serve())
    for _ in range(100):
        if srv.started:
            break
        await asyncio.sleep(0.05)
    yield app, f'http://127.0.0.1:{port}'
    srv.should_exit = True
    await task


async def test_tools_listed_and_read_tools_work(server):
    app, base = server
    await Add_TestRun(app.state.pool, family='mcpfam', quant='Q4', tps=77, tags=('McpTag',))
    async with Client(base + '/mcp/') as client:
        names = {t.name for t in (await client.list_tools()).tools}
        assert {'list_runs', 'get_run', 'compare_runs', 'get_tradeoff', 'list_hosts', 'list_jobs', 'list_tests', 'get_filter_options', 'queue_run'} <= names
        res = await client.call_tool('list_runs', {'family': 'mcpfam'})
        text = res.content[0].text
        assert '"mcpfam"' in text and '"total":1' in text.replace(' ', '')
        opts = await client.call_tool('get_filter_options', {})
        assert 'McpTag' in opts.content[0].text
        tests = await client.call_tool('list_tests', {})
        ids = {json.loads(c.text)['id'] for c in tests.content}
        assert {'quality.coding', 'quality.longcontext', 'quality.needle', 'quality.mmlupro'} <= ids
        assert 'quality.mmlu' not in ids


async def test_get_run_returns_each_scores_counts_so_a_client_can_tell_a_cut_off_zero_from_a_real_one(server):
    app, base = server
    qid = await Add_TestRun(app.state.pool, kind='quality', family='mcpextra', tps=None, prompt_tokens=None, scores={'tools': 0})
    async with app.state.pool.connection() as conn:
        await conn.execute('UPDATE quality_scores SET extra = %s WHERE run_id = %s', (Jsonb({'truncated': 100, 'unreadable': 72, 'method_id': 'abc123'}), qid))
        await conn.commit()
    await Add_TestTelemetry(app.state.pool, qid, [('gpu0', 'throttle_reasons', 0x04)])
    async with Client(base + '/mcp/') as client:
        for tool, args in (('get_run', {'run_id': str(qid)}), ('compare_runs', {'run_ids': [str(qid)]})):
            response = await client.call_tool(tool, args)
            item = json.loads(response.content[0].text)
            if tool == 'compare_runs':
                item = item['runs'][0]
            assert item['run']['telemetry_summary']['gpus']['gpu0']['throttle_reasons'] == ['Power cap']
            score = item['quality'][0]
            assert (score['percent'], score['truncated'], score['unreadable']) == (0, 100, 72), tool
            assert score['extra']['method_id'] == 'abc123'


async def test_queue_run_is_disabled_by_default_and_checks_input_when_enabled(server, monkeypatch):
    app, base = server
    async with app.state.pool.connection() as conn:
        await conn.execute("INSERT INTO hosts (name) VALUES ('mcp-host') ON CONFLICT DO NOTHING")
        await conn.commit()
    async with Client(base + '/mcp/') as client:
        off = await client.call_tool('queue_run', {'host': 'mcp-host', 'tests': ['speed.short']})
        assert 'disabled' in off.content[0].text
        monkeypatch.setenv('RIGMETRIC_MCP_ALLOW_WRITE', '1')
        assert 'unknown host' in (await client.call_tool('queue_run', {'host': 'nope', 'tests': ['speed.short']})).content[0].text
        assert 'unknown test' in (await client.call_tool('queue_run', {'host': 'mcp-host', 'tests': ['bogus']})).content[0].text
        ok = await client.call_tool('queue_run', {'host': 'mcp-host', 'tests': ['speed.short']})
        assert 'queued' in ok.content[0].text
    jobs = (await httpx.AsyncClient().get(base + '/api/jobs?status=queued')).json()
    assert any(j['trigger'] == 'mcp' for j in jobs)


async def test_mcp_answers_a_proxied_hostname_and_the_path_without_a_slash(server):
    _, base = server
    body = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize',
            'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}}}
    async with httpx.AsyncClient() as http:
        r = await http.post(base + '/mcp', json=body, headers={'Host': 'rigmetric.example.test', 'Accept': 'application/json, text/event-stream'})
    assert r.status_code == 200 and 'serverInfo' in r.text
    assert '"name":"RigMetric"' in r.text.replace(' ', '')


async def test_queue_preserves_explicit_target_and_step_parameters(server, monkeypatch):
    app, base = server
    monkeypatch.setenv('RIGMETRIC_MCP_ALLOW_WRITE', '1')
    async with app.state.pool.connection() as conn:
        await conn.execute("INSERT INTO hosts (name) VALUES ('mcp-target-host') ON CONFLICT DO NOTHING")
        await conn.commit()
    async with Client(base + '/mcp/') as client:
        result = await client.call_tool('queue_run', {'host': 'mcp-target-host', 'engine': 'strata', 'model': 'chosen-model',
            'steps': [{'test': 'speed.short', 'params': {'runs': 7}}]})
        assert 'queued' in result.content[0].text
        invalid = await client.call_tool('queue_run', {'host': 'mcp-target-host', 'tests': ['speed.short'], 'steps': [{'test': 'speed.short'}]})
        assert 'not both' in invalid.content[0].text
    async with app.state.pool.connection() as conn:
        job = await (await conn.execute("SELECT steps FROM jobs WHERE host_id=(SELECT id FROM hosts WHERE name='mcp-target-host') ORDER BY queued_at DESC LIMIT 1")).fetchone()
    assert job['steps'] == [{'test': 'speed.short', 'params': {'runs': 7, 'engine': 'strata', 'model': 'chosen-model'}}]


async def test_cancel_job_is_gated_and_cancels_a_queued_job(server, monkeypatch):
    app, base = server
    async with app.state.pool.connection() as conn:
        await conn.execute("INSERT INTO hosts (name) VALUES ('mcp-cancel-host') ON CONFLICT DO NOTHING")
        await conn.commit()
    async with Client(base + '/mcp/') as client:
        monkeypatch.setenv('RIGMETRIC_MCP_ALLOW_WRITE', '1')
        queued = await client.call_tool('queue_run', {'host': 'mcp-cancel-host', 'tests': ['speed.short']})
        job_id = json.loads(queued.content[0].text)['job_id']
        monkeypatch.delenv('RIGMETRIC_MCP_ALLOW_WRITE')
        assert 'disabled' in (await client.call_tool('cancel_job', {'job_id': job_id})).content[0].text
        monkeypatch.setenv('RIGMETRIC_MCP_ALLOW_WRITE', '1')
        assert 'not found' in (await client.call_tool('cancel_job', {'job_id': 'nope'})).content[0].text
        assert 'was' in (await client.call_tool('cancel_job', {'job_id': job_id})).content[0].text
        assert 'already cancelled' in (await client.call_tool('cancel_job', {'job_id': job_id})).content[0].text


async def test_mcp_cancel_running_job_prevents_reconciliation_from_resuming_it(server, monkeypatch):
    app, base = server
    monkeypatch.setenv('RIGMETRIC_MCP_ALLOW_WRITE', '1')
    async with app.state.pool.connection() as conn:
        host = await (await conn.execute("INSERT INTO hosts (name) VALUES ('mcp-cancel-running') RETURNING id")).fetchone()
        job = await (await conn.execute(
            "INSERT INTO jobs (host_id, trigger, steps, status) VALUES (%s, 'mcp', %s, 'running') RETURNING id",
            (host['id'], Jsonb([{'test': 'quality.longcontext'}])),
        )).fetchone()
    async with Client(base + '/mcp/') as client:
        response = await client.call_tool('cancel_job', {'job_id': str(job['id'])})
        assert json.loads(response.content[0].text) == {'ok': True, 'was': 'running'}
    async with app.state.pool.connection() as conn:
        await Mark_Interrupted(conn, host['id'], None)
        rows = await (await conn.execute('SELECT id, status FROM jobs WHERE host_id = %s', (host['id'],))).fetchall()
        assert rows == [{'id': job['id'], 'status': 'cancelled'}]


async def test_api_tools_are_exposed_and_proxy_with_gating(server, monkeypatch):
    app, base = server
    async with Client(base + '/mcp/') as client:
        names = {t.name for t in (await client.list_tools()).tools}
        for n in ('delete_run', 'rerun_run', 'rerun_job', 'delete_job', 'list_plans', 'create_plan', 'update_plan', 'delete_plan', 'list_schedules', 'create_schedule',
                  'set_schedule_enabled', 'delete_schedule', 'update_host_profile', 'delete_host', 'get_run_telemetry', 'export_runs', 'get_context_scaling',
                  'get_hardware_comparison', 'request_agent_update', 'get_recovery_settings', 'list_downloads', 'get_health', 'get_me', 'list_users', 'get_audit_log', 'list_ai_modes'):
            assert n in names, n
        assert 'ok' in (await client.call_tool('get_health', {})).content[0].text
        assert not (await client.call_tool('list_plans', {})).is_error   # an empty list has no content blocks
        assert 'disabled' in (await client.call_tool('create_plan', {'plan': {'name': 'x', 'steps': []}})).content[0].text
        monkeypatch.setenv('RIGMETRIC_MCP_ALLOW_WRITE', '1')
        created = json.loads((await client.call_tool('create_plan', {'plan': {'name': 'mcp-plan', 'steps': [{'test': 'speed.short'}]}})).content[0].text)
        assert created['name'] == 'mcp-plan'
        assert 'error' in (await client.call_tool('delete_run', {'run_id': '00000000-0000-0000-0000-000000000000'})).content[0].text
        await client.call_tool('delete_plan', {'plan_id': created['id']})


async def test_mcp_compare_standings_and_host_reference(server):
    from tests.test_compare import Add_Answers

    app, base = server
    pool = app.state.pool
    best = await Add_TestRun(pool, kind='quality', family='mcp-high', scores={'coding': 90}, summary={'method_id': 'mcp-ranking'})
    other = await Add_TestRun(pool, kind='quality', family='mcp-low', scores={'coding': 60}, summary={'method_id': 'mcp-ranking'})
    await Add_Answers(pool, best, 90)
    await Add_Answers(pool, other, 60)
    config = {'engine': 'example', 'sets': ['reasoning'], 'size': 100}
    state = {'status': 'passed'}
    async with pool.connection() as conn:
        await conn.execute("INSERT INTO hosts (name, reference, reference_state) VALUES ('mcp-reference-host', %s, %s)", (Jsonb(config), Jsonb(state)))
    async with Client(base + '/mcp/') as client:
        comparison = await client.call_tool('compare_runs', {'run_ids': [str(other), str(best)]})
        assert json.loads(comparison.content[0].text)['hosts'][0]['comparisons'][0]['verdict'] == 'b better'
        standings = json.loads((await client.call_tool('get_standings', {'set_name': 'coding', 'host': 'H1'})).content[0].text)
        assert [(row['id'], row['versus_best']['verdict']) for row in standings['rows']] == [(str(best), 'best'), (str(other), 'a better')]
        public = json.loads((await client.call_tool('get_standings', {'set_name': 'ifeval', 'host': 'H1'})).content[0].text)
        assert public['public_set_label'].startswith('Public set:')
        hosts = [json.loads(row.text) for row in (await client.call_tool('list_hosts', {})).content]
        host = next(h for h in hosts if h['name'] == 'mcp-reference-host')
        assert host['reference'] == config and host['reference_state'] == state


async def test_get_run_and_list_hide_invalid_results_and_keep_annotations(server):
    app, base = server
    run_id = await Add_TestRun(app.state.pool, kind='quality', family='mcp-invalid-result', status='unsupported',
                               settings={'test': 'quality.reasoning', 'size': 100}, scores={'reasoning': 90},
                               summary={'method_id': 'fixture-method', 'thinking': 'off'})
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE runs SET exclusion_reason = 'Reasoning was enabled', note = 'Review the template' WHERE id = %s", (run_id,))
    async with Client(base + '/mcp/') as client:
        detail = json.loads((await client.call_tool('get_run', {'run_id': str(run_id)})).content[0].text)
        assert detail['quality'] == []
        listed = json.loads((await client.call_tool('list_runs', {'family': 'mcp-invalid-result', 'excluded': 'true'})).content[0].text)
        row, = listed['runs']
        for run in (detail['run'], row):
            assert (run['test'], run['size'], run['score'], run['method_id'], run['thinking'], run['sample_count']) == (
                'quality.reasoning', 100, None, 'fixture-method', 'off', 0)
            assert run['exclusion_reason'] == 'Reasoning was enabled' and run['note'] == 'Review the template'
            assert 'medians' not in run['summary']
