"""Update an agent from the server's downloads, only when its host is idle: requested, sent once idle, confirmed by the new build's hash, never blocking jobs for good."""
import hashlib
import time

import httpx
import pytest
import pytest_asyncio
from starlette.testclient import TestClient

from app import auth, main
from tests.helpers import Run_App
from tests.test_agent_flow import Enrol, Wait_For

NEW = b'NEW AGENT BUILD'
NEW_SHA = hashlib.sha256(NEW).hexdigest()
OLD_SHA = hashlib.sha256(b'OLD AGENT BUILD').hexdigest()


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    (tmp_path / 'rigmetric-agent-linux-amd64').write_bytes(NEW)
    (tmp_path / 'VERSION').write_text('v9.9\n')
    (tmp_path / 'SHA256SUMS').write_text(f'{NEW_SHA}  rigmetric-agent-linux-amd64\n')
    monkeypatch.setenv('RIGMETRIC_DOWNLOADS_DIR', str(tmp_path))
    return tmp_path


@pytest.fixture
def web(database_url, monkeypatch, downloads):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '0.2')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')
    with TestClient(main.Create_App()) as client:
        yield client


def Hello(ws, sha):
    ws.send_json({'type': 'hello', 'os': 'linux', 'arch': 'amd64', 'agent_version': 't', 'agent_sha256': sha, 'capabilities': ['endpoint'], 'hardware': {}})
    assert ws.receive_json()['type'] == 'welcome'
    assert ws.receive_json()['type'] == 'discovery.settings'


def Profile(web, host_id):
    return [h for h in web.get('/api/hosts').json() if h['id'] == host_id][0].get('profile') or {}


def test_an_idle_host_is_updated_and_the_request_ends_when_the_new_build_reports_in(web):
    host = Enrol(web, 'upd-1')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws, OLD_SHA)
        assert web.post(f"/api/hosts/{host['id']}/update").status_code == 202
        msg = ws.receive_json()
        assert msg['type'] == 'agent.update' and msg['sha256'] == NEW_SHA and msg['path'] == '/downloads/rigmetric-agent-linux-amd64'
        ws.send_json({'type': 'agent.update.result', 'ok': True, 'file': msg['file'], 'error': ''})
    Wait_For(lambda: [h for h in web.get('/api/hosts').json() if h['id'] == host['id'] and not h['online']])
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws, NEW_SHA)   # the restarted agent runs the new build
        Wait_For(lambda: 'update_pending' not in Profile(web, host['id']) and Profile(web, host['id']).get('last_update', {}).get('ok') is True)


def test_a_busy_host_is_not_updated_until_its_job_ends_and_new_jobs_wait_behind_the_update(web):
    host = Enrol(web, 'upd-2')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws, OLD_SHA)
        job = web.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}]}).json()
        assert ws.receive_json()['type'] == 'job.start'
        assert web.post(f"/api/hosts/{host['id']}/update").status_code == 202
        time.sleep(1.5)   # several scheduler ticks: nothing may be sent while the job runs
        assert 'sent_epoch' not in Profile(web, host['id'])['update_pending']
        second = web.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}]}).json()
        ws.send_json({'type': 'job.finish', 'job_id': job['id'], 'status': 'done'})
        assert ws.receive_json()['type'] == 'agent.update'   # the update goes first; the second job waits behind it
        Wait_For(lambda: [j for j in web.get('/api/jobs?status=queued').json() if j['id'] == second['id'] and j['reason'] == 'agent update pending'])


def test_a_failed_update_is_recorded_and_does_not_block_jobs(web):
    host = Enrol(web, 'upd-3')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws, OLD_SHA)
        web.post(f"/api/hosts/{host['id']}/update")
        assert ws.receive_json()['type'] == 'agent.update'
        ws.send_json({'type': 'agent.update.result', 'ok': False, 'file': 'x', 'error': 'the download SHA-256 did not match'})
        Wait_For(lambda: Profile(web, host['id']).get('last_update', {}).get('ok') is False)
        assert 'update_pending' not in Profile(web, host['id'])
        assert 'did not match' in Profile(web, host['id'])['last_update']['error']
        web.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}]})
        assert ws.receive_json()['type'] == 'job.start'


def test_cancelling_a_pending_update_and_hosts_with_no_build(web, downloads):
    host = Enrol(web, 'upd-4')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws, OLD_SHA)
        assert web.post(f"/api/hosts/{host['id']}/update").status_code == 202
        assert web.delete(f"/api/hosts/{host['id']}/update").json() == {'pending': False}
        assert 'update_pending' not in Profile(web, host['id'])
    other = Enrol(web, 'upd-5')
    with web.websocket_connect(f"/ws/agent?token={other['token']}") as ws:
        ws.send_json({'type': 'hello', 'os': 'plan9', 'arch': 'mips', 'agent_version': 't', 'capabilities': [], 'hardware': {}})
        assert ws.receive_json()['type'] == 'welcome'
        assert ws.receive_json()['type'] == 'discovery.settings'
        assert web.post(f"/api/hosts/{other['id']}/update").status_code == 409
    assert web.post('/api/hosts/00000000-0000-0000-0000-000000000000/update').status_code == 404


@pytest_asyncio.fixture
async def secured(database_url, monkeypatch, downloads):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.delenv('RIGMETRIC_AUTH', raising=False)
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '600')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    application = main.Create_App()
    async with Run_App(application):
        yield application


async def test_an_agent_can_download_its_update_with_its_host_token_but_nobody_else_can(secured):
    token = 'host-token-for-the-download-test'
    async with secured.state.pool.connection() as conn:
        await conn.execute('INSERT INTO hosts (name, token_hash) VALUES (%s, %s)', ('dl-host', auth.Get_TokenHash(token)))
        await conn.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=secured), base_url='http://t') as c:
        ok = await c.get('/downloads/rigmetric-agent-linux-amd64', headers={'Authorization': f'Bearer {token}'})
        assert ok.status_code == 200 and ok.content == NEW
        assert (await c.get('/downloads/rigmetric-agent-linux-amd64')).status_code == 401
        assert (await c.get('/downloads/rigmetric-agent-linux-amd64', headers={'Authorization': 'Bearer not-a-token'})).status_code == 401


def test_update_is_offered_only_while_the_host_runs_an_older_build(web):
    host = Enrol(web, 'upd-avail')
    def Available():
        return [h for h in web.get('/api/hosts').json() if h['id'] == host['id']][0]['update_available']
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws, OLD_SHA)
        assert Available() is True
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws, NEW_SHA)
        Wait_For(lambda: Available() is False)


def test_the_hosts_list_names_the_newest_agent_version(web):
    host = Enrol(web, 'upd-version')
    with web.websocket_connect(f"/ws/agent?token={host['token']}") as ws:
        Hello(ws, OLD_SHA)
        assert [h for h in web.get('/api/hosts').json() if h['id'] == host['id']][0]['latest_agent_version'] == 'v9.9'
