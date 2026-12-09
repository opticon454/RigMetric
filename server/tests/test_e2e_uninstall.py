"""End to end uninstall: build and run the real Go agent binary, trigger uninstall via the server, assert cleanup."""
import asyncio
import hashlib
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

from app import main
from app.auth import Hash_Password, Make_Token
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


@pytest_asyncio.fixture
async def stack(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '0.3')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    api = Served(main.Create_App())
    await api.Start()
    yield api
    await api.Stop()


def Start_Agent(binary, api, token, tmp_path, name):
    config_path = tmp_path / f'{name}.json'
    config_path.write_text(json.dumps({
        'server': api.url,
        'spool_dir': str(tmp_path / f'spool-{name}'),
        'telemetry_interval_seconds': 1,
        'cache_dir': str(tmp_path / f'cache-{name}'),
        'engines': [{'name': 'fake', 'base_url': 'http://127.0.0.1:9999', 'model': 'fake', 'engine': 'FakeEngine', 'family': f'e2e-{name}',
                     'quantisation': 'Q4', 'gpu_mode': 'a5000', 'tags': ['Coding']}],
    }))
    env_file = tmp_path / f'{name}.json.env'
    env_file.write_text('')
    copied_binary = tmp_path / pathlib.Path(binary).name
    shutil.copy2(binary, copied_binary)
    return subprocess.Popen([str(copied_binary), '--config', str(config_path), 'run'],
                            env={**os.environ, 'RIGMETRIC_AGENT_TOKEN': token},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


async def Wait_For(check, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        value = await check()
        if value:
            return value
        await asyncio.sleep(0.2)
    raise AssertionError('timed out waiting for the condition')


async def test_uninstall_online_agent_exits_and_cleans_up(stack, agent_binary, tmp_path):
    """POST /api/hosts/{id}/uninstall as admin: 202, agent exits, temp files gone, host+runs remain, audit log entry."""
    api = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=10) as http:
        host = (await http.post('/api/hosts', json={'name': 'uninstall-host'})).json()
        agent = Start_Agent(agent_binary, api, host['token'], tmp_path, 'uninstall')
        try:
            async def online():
                return [h for h in (await http.get('/api/hosts')).json() if h['name'] == 'uninstall-host' and h['online']]
            await Wait_For(online)

            result = (await http.post(f'/api/hosts/{host["id"]}/uninstall')).json()
            assert result['sent'] is True

            async def exited():
                return agent.poll() is not None
            assert await Wait_For(exited, seconds=15), 'agent did not exit within 15 seconds'

            config_path = tmp_path / 'uninstall.json'
            env_file = tmp_path / 'uninstall.json.env'
            cache_dir = tmp_path / 'cache-uninstall'
            spool_dir = tmp_path / 'spool-uninstall'
            assert not config_path.exists(), 'config file still exists'
            assert not env_file.exists(), 'env file still exists'
            assert not cache_dir.exists(), 'cache dir still exists'
            assert not spool_dir.exists(), 'spool dir still exists'
            assert not (tmp_path / os.path.basename(agent_binary)).exists(), 'copied binary still exists'
            assert pathlib.Path(agent_binary).is_file(), 'the supplied build artefact must be kept'

            hosts = (await http.get('/api/hosts')).json()
            assert any(h['name'] == 'uninstall-host' for h in hosts), 'host record was removed'

            async with api.app.state.pool.connection() as conn:
                rows = await (await conn.execute(
                    "SELECT count(*) AS n FROM audit_log WHERE action = 'host.uninstall'")).fetchone()
                assert rows['n'] >= 1, 'no audit log entry for host.uninstall'
        finally:
            if agent.poll() is None:
                agent.send_signal(signal.SIGTERM)
                agent.wait(timeout=5)


async def test_uninstall_offline_host_returns_409(stack, agent_binary, tmp_path):
    """Uninstall an offline host: 409 conflict."""
    api = stack
    async with httpx.AsyncClient(base_url=api.url, timeout=10) as http:
        host = (await http.post('/api/hosts', json={'name': 'uninstall-offline-2'})).json()
        result = await http.post(f'/api/hosts/{host["id"]}/uninstall')
        assert result.status_code == 409
        assert result.json()['detail'] == 'The agent is offline'


async def test_viewer_gets_403_on_uninstall(database_url, agent_binary, tmp_path, monkeypatch):
    """A viewer role cannot uninstall: 403 forbidden."""
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    pool = await main.db.Open_Pool(database_url)
    async with pool.connection() as conn:
        await conn.execute('TRUNCATE users, api_tokens, sessions CASCADE')
        await conn.commit()

    admin_password = Hash_Password('admin-passphrase-12345')
    viewer_password = Hash_Password('viewer-passphrase-12345')
    viewer_token = Make_Token('rmu_')

    async with pool.connection() as conn:
        admin_row = await (await conn.execute(
            "INSERT INTO users (username, display_name, password_hash, role) VALUES (%s, %s, %s, 'admin') RETURNING id",
            ('admin', 'Admin', admin_password))).fetchone()
        viewer_row = await (await conn.execute(
            "INSERT INTO users (username, display_name, password_hash, role, must_change_password) VALUES (%s, %s, %s, 'viewer', false) RETURNING id",
            ('viewer', 'Viewer', viewer_password))).fetchone()
        await conn.execute(
            'INSERT INTO api_tokens (user_id, name, token_hash) VALUES (%s, %s, %s)',
            (viewer_row['id'], 'test-token', hashlib.sha256(viewer_token.encode()).hexdigest()))
        await conn.commit()

    admin_token = Make_Token('rmu_')
    async with pool.connection() as conn:
        await conn.execute(
            'INSERT INTO api_tokens (user_id, name, token_hash) VALUES (%s, %s, %s)',
            (admin_row['id'], 'admin-token', hashlib.sha256(admin_token.encode()).hexdigest()))
        await conn.commit()

    app = main.Create_App()
    served = Served(app)
    await served.Start()
    try:
        async with httpx.AsyncClient(base_url=served.url, timeout=10) as http:
            host = (await http.post('/api/hosts', json={'name': 'viewer-test-host'},
                                    headers={'Authorization': f'Bearer {admin_token}'})).json()
            result = await http.post(f'/api/hosts/{host["id"]}/uninstall',
                                     headers={'Authorization': f'Bearer {viewer_token}'})
            assert result.status_code == 403
            assert 'admin' in result.json()['detail'].lower()
    finally:
        await served.Stop()
