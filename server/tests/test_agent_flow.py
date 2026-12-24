"""End to end over a real WebSocket: enrol, connect, run a job, stream samples and telemetry, get interrupted and resumed."""
import time

import psycopg
import pytest
from starlette.testclient import TestClient

from app import main


@pytest.fixture
def web(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '0.2')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')
    app = main.Create_App()
    with TestClient(app) as client:
        yield client


def Wait_For(check, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError('timed out waiting for the condition')


def Enrol(web, name):
    return web.post('/api/hosts', json={'name': name}).json()


def Hello(ws, active=None):
    ws.send_json({'type': 'hello', 'os': 'linux', 'arch': 'amd64', 'agent_version': 't', 'capabilities': ['endpoint', 'docker'],
                  'hardware': {'gpus': [{'name': 'RTX A5000', 'vram_mib': 24564}]}, 'active_job_id': active})
    assert ws.receive_json()['type'] == 'welcome'
    assert ws.receive_json()['type'] == 'discovery.settings'


def test_bad_token_is_refused(web):
    with pytest.raises(Exception):
        with web.websocket_connect('/ws/agent?token=nope') as ws:
            ws.receive_json()


def test_run_samples_telemetry_and_stats(web):
    host = Enrol(web, 'flow-1')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws)
        ws.send_json({'type': 'run.start', 'ref': 'r1', 'run': {'kind': 'speed', 'engine': 'Fake', 'family': 'flowmodel', 'quantisation': 'Q4', 'gpu_mode': 'a5000', 'tags': ['Coding']}})
        created = ws.receive_json()
        assert created['type'] == 'run.created' and created['ref'] == 'r1'
        run_id = created['run_id']
        ws.send_json({'type': 'run.samples', 'run_id': run_id, 'samples': [
            {'seq': i, 'prompt_tokens': 256, 'output_tokens': 128, 'ttft_ms': 100 + i, 'latency_ms': 1000 + 10 * i, 'prefill_tps': 600, 'decode_tps': 200 + i} for i in range(5)]
            + [{'seq': -1, 'phase': 'warmup', 'decode_tps': 1}]})
        ws.send_json({'type': 'telemetry', 'run_id': run_id, 'samples': [{'ts': time.time(), 'device': 'gpu0', 'metric': 'power_w', 'value': 180.5},
                                                                          {'ts': time.time(), 'device': 'gpu0', 'metric': 'temp_c', 'value': 61}]})
        ws.send_json({'type': 'run.finish', 'run_id': run_id, 'status': 'complete', 'summary': {'note': 'ok'}})
        def check_run():
            r = web.get(f'/api/runs/{run_id}')
            if r.status_code != 200:
                return False
            d = r.json()
            return d.get('run', {}).get('status') == 'complete'
        Wait_For(check_run)
    detail = web.get(f'/api/runs/{run_id}').json()
    assert detail['run']['summary']['medians']['decode_tokens_per_second'] == 202   # warm-up sample excluded
    assert detail['stats']['ttft_ms']['p50'] == 102 and detail['stats']['decode_tps']['count'] == 5
    assert detail['run']['prompt_tokens'] == 256 and detail['host']['name'] == 'flow-1'
    tel = web.get(f'/api/runs/{run_id}/telemetry').json()
    assert tel['total'] == 2 and {p['metric'] for p in tel['points']} == {'power_w', 'temp_c'}
    host_row = [h for h in web.get('/api/hosts').json() if h['name'] == 'flow-1'][0]
    assert host_row['hardware']['gpus'][0]['name'] == 'RTX A5000' and host_row['hardware']['agent']['capabilities'] == ['endpoint', 'docker']


@pytest.mark.parametrize('status', ['interrupted', 'complete'])
def test_quality_finish_counts_only_answered_questions_when_interrupted(web, status):
    host = Enrol(web, f'quality-count-{status}')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws)
        ws.send_json({'type': 'run.start', 'ref': 'quality-count', 'run': {'kind': 'quality'}})
        run_id = ws.receive_json()['run_id']
        ws.send_json({'type': 'run.samples', 'run_id': run_id, 'samples': [
            {'seq': 0, 'ok': True}, {'seq': 1, 'ok': False}, {'seq': 2, 'phase': 'warmup'}]})
        summary = {'total': 10, 'answered': 9, 'metrics': {'overall': {'percent': 11.1}}}
        ws.send_json({'type': 'run.finish', 'run_id': run_id, 'status': status, 'summary': summary, 'scores': [
            {'set_name': 'reasoning', 'correct': 1, 'total': 10, 'percent': 11.1, 'extra': {**summary, 'ci95': [0, 30]}}]})

        def finished():
            detail = web.get(f'/api/runs/{run_id}').json()
            return detail if detail['run']['status'] == status else None

        detail = Wait_For(finished)
    result = detail['run']['summary']
    score, = detail['quality']
    if status == 'interrupted':
        assert result['answered'] == 1 and result['total'] == 2 and result['requested_total'] == 10
        assert score['percent'] is None and score['total'] == 2
        assert score['extra']['answered'] == 1 and 'ci95' not in score['extra']
        assert 'metrics' not in result and 'metrics' not in score['extra']
    else:
        assert all(result[key] == value for key, value in summary.items())
        assert score['percent'] == 11.1 and score['total'] == 10


def test_live_telemetry_flags_throttling_on_any_run_kind(web, database_url):
    host = Enrol(web, 'flow-throttle')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws)
        ws.send_json({'type': 'run.start', 'ref': 'q1', 'run': {'kind': 'quality', 'engine': 'Fake', 'family': 'throttlemodel', 'quantisation': 'Q4',
                                                                'gpu_mode': 'a5000', 'tags': ['Coding']}})
        run_id = ws.receive_json()['run_id']
        for mask in (0x01, 0x04):   # idle is not a slowdown, power cap is
            ws.send_json({'type': 'telemetry', 'run_id': run_id, 'samples': [{'ts': time.time(), 'device': 'gpu0', 'metric': 'throttle_reasons', 'value': mask}]})
        with psycopg.connect(database_url, autocommit=True) as conn:
            def flags():
                rows = conn.execute("SELECT (payload->>'throttled')::boolean FROM events WHERE type = 'telemetry' AND run_id = %s ORDER BY id", (run_id,)).fetchall()
                return [r[0] for r in rows] if len(rows) == 2 else None
            assert Wait_For(flags) == [False, True]
        rows = web.get('/api/runs?family=throttlemodel').json()['runs']
        assert rows[0]['kind'] == 'quality' and rows[0]['status'] == 'running' and rows[0]['throttled']


def test_job_dispatch_progress_and_finish(web):
    host = Enrol(web, 'flow-2')
    plan = web.post('/api/plans', json={'name': 'jobplan', 'steps': [{'test': 'speed.short'}, {'test': 'quality.reasoning'}]}).json()
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws)
        job = web.post('/api/jobs', json={'host_id': host['id'], 'plan_id': plan['id']}).json()
        start = ws.receive_json()
        assert start['type'] == 'job.start' and start['job_id'] == job['id'] and len(start['steps']) == 2
        # a second job waits and says why
        second = web.post('/api/jobs', json={'host_id': host['id'], 'plan_id': plan['id']}).json()
        waiting = Wait_For(lambda: [j for j in web.get('/api/jobs?status=queued').json() if j['id'] == second['id'] and j['reason']])
        assert 'another job is running' in waiting[0]['reason']
        ws.send_json({'type': 'job.progress', 'job_id': job['id'], 'progress': {'step_index': 1, 'step': 'quality.reasoning'}})
        ws.send_json({'type': 'job.finish', 'job_id': job['id'], 'status': 'done'})
        Wait_For(lambda: [j for j in web.get('/api/jobs?status=done').json() if j['id'] == job['id']])
        again = ws.receive_json()   # the queued job starts once the host is free
        assert again['type'] == 'job.start' and again['job_id'] == second['id']


def test_cancel_queued_and_offline_reason(web):
    host = Enrol(web, 'flow-3')
    job = web.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}]}).json()
    web.patch(f"/api/hosts/{host['id']}/profile", json={'maintenance': True})
    Wait_For(lambda: [j for j in web.get('/api/jobs?status=queued').json() if j['id'] == job['id'] and j['reason'] == 'host is in maintenance'])
    web.patch(f"/api/hosts/{host['id']}/profile", json={'maintenance': False})
    Wait_For(lambda: [j for j in web.get('/api/jobs?status=queued').json() if j['id'] == job['id'] and j['reason'] == 'host is offline'])
    assert web.post(f"/api/jobs/{job['id']}/cancel").status_code == 200
    assert web.post(f"/api/jobs/{job['id']}/cancel").status_code == 409


def test_interrupted_job_is_marked_and_resumed_from_the_unfinished_step(web):
    host = Enrol(web, 'flow-4')
    plan = web.post('/api/plans', json={'name': 'resumeplan', 'steps': [{'test': 'speed.short'}, {'test': 'quality.reasoning'}, {'test': 'quality.tools'}]}).json()
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws)
        job = web.post('/api/jobs', json={'host_id': host['id'], 'plan_id': plan['id']}).json()
        assert ws.receive_json()['type'] == 'job.start'
        ws.send_json({'type': 'run.start', 'ref': 'x', 'job_id': job['id'], 'run': {'kind': 'speed', 'family': 'crashfam'}})
        run_id = ws.receive_json()['run_id']
        ws.send_json({'type': 'job.progress', 'job_id': job['id'], 'progress': {'step_index': 1}})
        Wait_For(lambda: [j for j in web.get('/api/jobs?status=running').json() if j['id'] == job['id'] and j['progress'].get('step_index') == 1])
    # the agent vanished (machine crashed); it comes back with no active job
    Wait_For(lambda: [h for h in web.get('/api/hosts').json() if h['name'] == 'flow-4' and not h['online']])
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws, active=None)
        lost = Wait_For(lambda: [j for j in web.get('/api/jobs?status=interrupted').json() if j['id'] == job['id']])
        assert 'restarted' in lost[0]['reason']
        resumed = ws.receive_json()
        assert resumed['type'] == 'job.start' and [s['test'] for s in resumed['steps']] == ['quality.reasoning', 'quality.tools']
    assert web.get(f'/api/runs/{run_id}').json()['run']['status'] == 'interrupted'


@pytest.mark.parametrize('still_active', [False, True])
def test_cancel_requested_offline_is_reconciled_without_resuming(web, still_active):
    host = Enrol(web, f'flow-cancel-offline-{still_active}')
    url = f"/ws/agent?token={host['token']}"
    with web.websocket_connect(url) as ws:
        Hello(ws)
        job = web.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'quality.reasoning'}]}).json()
        assert ws.receive_json()['type'] == 'job.start'
        ws.send_json({'type': 'run.start', 'ref': 'cancel', 'job_id': job['id'], 'run': {'kind': 'quality'}})
        run_id = ws.receive_json()['run_id']
    Wait_For(lambda: [h for h in web.get('/api/hosts').json() if h['id'] == host['id'] and not h['online']])
    assert web.post(f"/api/jobs/{job['id']}/cancel").status_code == 200

    with web.websocket_connect(url) as ws:
        Hello(ws, active=job['id'] if still_active else None)
        if still_active:
            assert ws.receive_json() == {'type': 'job.cancel', 'job_id': job['id']}
            ws.send_json({'type': 'job.finish', 'job_id': job['id'], 'status': 'cancelled'})
        Wait_For(lambda: [j for j in web.get('/api/jobs', params={'status': 'cancelled', 'host_id': host['id']}).json() if j['id'] == job['id']])
        jobs = web.get('/api/jobs', params={'host_id': host['id']}).json()
        assert [j['id'] for j in jobs] == [job['id']]
        assert web.get(f'/api/runs/{run_id}').json()['run']['status'] == 'cancelled'


def test_a_cancelled_job_does_not_leave_its_run_marked_running(web):
    """Issue 100: the agent stops the job without finishing the run in flight; completed runs of the same job keep their result."""
    host = Enrol(web, 'flow-cancel')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws)
        job = web.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'quality.reasoning'}, {'test': 'quality.tools'}]}).json()
        assert ws.receive_json()['type'] == 'job.start'
        ids = []
        for ref in ('a', 'b'):
            ws.send_json({'type': 'run.start', 'ref': ref, 'job_id': job['id'], 'run': {'kind': 'quality', 'family': 'cancelfam'}})
            ids.append(ws.receive_json()['run_id'])
        ws.send_json({'type': 'run.finish', 'run_id': ids[0], 'status': 'complete', 'scores': []})
        Wait_For(lambda: web.get(f'/api/runs/{ids[0]}').json()['run']['status'] == 'complete')
        ws.send_json({'type': 'job.finish', 'job_id': job['id'], 'status': 'cancelled'})
        Wait_For(lambda: [j for j in web.get('/api/jobs?status=cancelled').json() if j['id'] == job['id']])
    done, stuck = (web.get(f'/api/runs/{i}').json()['run'] for i in ids)
    assert done['status'] == 'complete' and stuck['status'] == 'cancelled' and stuck['finished_at'] is not None


def test_uninstall_offline_host_returns_409(web):
    host = Enrol(web, 'uninstall-offline')
    result = web.post(f"/api/hosts/{host['id']}/uninstall")
    assert result.status_code == 409
    assert result.json()['detail'] == 'The agent is offline'


def test_uninstall_online_agent_receives_message(web):
    host = Enrol(web, 'uninstall-online')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws)
        result = web.post(f"/api/hosts/{host['id']}/uninstall")
        assert result.status_code == 202
        assert result.json()['sent'] is True
        end = time.time() + 5
        msg = None
        while time.time() < end:
            try:
                msg = ws.receive_json()
                if msg['type'] == 'uninstall':
                    break
            except Exception:
                time.sleep(0.1)
        assert msg is not None and msg['type'] == 'uninstall'


def test_event_catch_up_after_reconnect(database_url):
    """What a browser does after a dropped connection: Last-Event-ID replays only what it missed."""
    import asyncio
    from app import db, events

    async def scenario():
        pool = await db.Open_Pool(database_url)
        hub = events.EventHub(database_url, pool)
        await hub.Start()
        async with pool.connection() as conn:
            first = await events.Send_Event(conn, 'test.one', payload={'n': 1})
            await conn.commit()
        await asyncio.sleep(0.3)
        async with pool.connection() as conn:
            await events.Send_Event(conn, 'test.two', payload={'n': 2})
            await events.Send_Event(conn, 'test.three', payload={'n': 3})
            await conn.commit()
        frames = []
        watcher = hub.Watch(first)
        async for frame in watcher:
            if frame.startswith('id:'):
                frames.append(frame)
            if len(frames) == 2:
                break
        live = asyncio.create_task(anext(aiter(hub.Watch(None))))   # subscribed after the above: sees only new events
        await asyncio.sleep(0.2)
        async with pool.connection() as conn:
            await events.Send_Event(conn, 'test.live', payload={'n': 4})
            await conn.commit()
        got = await asyncio.wait_for(live, 5)
        await hub.Stop()
        await pool.close()
        return frames, got

    frames, live = asyncio.run(scenario())
    assert 'event: test.two' in frames[0] and 'event: test.three' in frames[1]
    assert 'test.live' in live or ': connected' in live


def test_a_running_job_survives_the_agent_reconnecting_with_it_active(web):
    """A server restart or a dropped connection must not fail a run the agent is still carrying out: the agent says which job it holds."""
    host = Enrol(web, 'flow-keep')
    plan = web.post('/api/plans', json={'name': 'keepplan', 'steps': [{'test': 'speed.short'}, {'test': 'quality.reasoning'}]}).json()
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws)
        job = web.post('/api/jobs', json={'host_id': host['id'], 'plan_id': plan['id']}).json()
        assert ws.receive_json()['type'] == 'job.start'
        ws.send_json({'type': 'job.progress', 'job_id': job['id'], 'progress': {'step_index': 1, 'step': 'quality.reasoning'}})
        Wait_For(lambda: [j for j in web.get('/api/jobs?status=running').json() if j['id'] == job['id'] and j['progress'].get('step_index') == 1])
    Wait_For(lambda: [h for h in web.get('/api/hosts').json() if h['name'] == 'flow-keep' and not h['online']])
    # the connection is back and the agent still holds the job (a tool it left running, or a step that never stopped)
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws, active=job['id'])
        time.sleep(1.5)
        assert [j for j in web.get('/api/jobs?status=running').json() if j['id'] == job['id']], 'the job must stay running'
        assert not [j for j in web.get('/api/jobs?status=interrupted').json() if j['id'] == job['id']]
        ws.send_json({'type': 'job.finish', 'job_id': job['id'], 'status': 'done'})
        Wait_For(lambda: [j for j in web.get('/api/jobs?status=done').json() if j['id'] == job['id']])


def test_a_job_can_only_name_gpus_the_host_reported(web):
    host = Enrol(web, 'flow-pick')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        ws.send_json({'type': 'hello', 'os': 'linux', 'arch': 'amd64', 'agent_version': 't', 'capabilities': ['endpoint'],
                      'hardware': {'gpus': [{'name': 'A', 'uuid': 'GPU-a', 'index': 0}, {'name': 'B', 'uuid': 'GPU-b', 'index': 1}]}, 'active_job_id': None})
        assert ws.receive_json()['type'] == 'welcome'
        assert ws.receive_json()['type'] == 'discovery.settings'
        step = lambda gpus: [{'test': 'speed.short', 'params': {'gpus': gpus}}]
        assert web.post('/api/jobs', json={'host_id': host['id'], 'steps': step(['GPU-b'])}).status_code == 201
        mixed = [{'test': 'speed.short', 'params': {'gpus': ['GPU-a', 'GPU-b']}}, {'test': 'speed.short'}]
        assert web.post('/api/jobs', json={'host_id': host['id'], 'steps': mixed}).status_code == 201
        listed = {j['gpus'] for j in web.get('/api/jobs').json() if j['host_id'] == host['id']}
        assert listed == {'B', 'A + B'}
        assert web.post('/api/jobs', json={'host_id': host['id'], 'steps': step(['GPU-z'])}).status_code == 422
        assert web.post('/api/jobs', json={'host_id': host['id'], 'steps': step('GPU-a')}).status_code == 422
        assert web.post('/api/jobs', json={'host_id': host['id'], 'steps': step(['GPU-a', 'GPU-a'])}).status_code == 422


def test_a_finished_job_can_be_deleted_but_not_a_queued_one(web):
    host = Enrol(web, 'flow-del')
    job = web.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}]}).json()
    assert web.delete(f"/api/jobs/{job['id']}").status_code == 409   # queued: stop it first
    assert web.post(f"/api/jobs/{job['id']}/cancel").status_code == 200
    assert web.delete(f"/api/jobs/{job['id']}").status_code == 200
    assert web.delete(f"/api/jobs/{job['id']}").status_code == 404
    assert job['id'] not in [j['id'] for j in web.get('/api/jobs').json()]


def test_commands_wait_for_welcome_and_initial_configuration(web):
    host = Enrol(web, 'flow-handshake')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        mine = next(h for h in web.get('/api/hosts').json() if h['id'] == host['id'])
        assert mine['online'] is False
        assert web.post(f"/api/hosts/{host['id']}/uninstall").status_code == 409
        job = web.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}]}).json()
        waiting = Wait_For(lambda: next((j for j in web.get('/api/jobs').json() if j['id'] == job['id'] and j['reason']), None))
        assert waiting['status'] == 'queued' and waiting['reason'] == 'host is offline'
        Hello(ws)   # welcome must be the first frame, even though a job was already queued
        start = ws.receive_json()
        assert start['type'] == 'job.start' and start['job_id'] == job['id']
        ws.send_json({'type': 'job.finish', 'job_id': job['id'], 'status': 'done'})
