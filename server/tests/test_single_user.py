"""Multi-user is opt in. Without it the server is either open (no password, API token for scripts and MCP) or protected by one shared access password."""
import httpx
import pytest
import pytest_asyncio

from app import auth, main
from app.auth import DEFAULT_USER_ID
from tests.helpers import Run_App, Served

PASSWORD = 'one shared access password'
BROWSER = {'Sec-Fetch-Site': 'same-origin', 'X-RigMetric-Client': 'test'}   # what the web interface sends
MCP_HEADERS = {'Accept': 'application/json, text/event-stream', 'Content-Type': 'application/json'}


async def Start(database_url, monkeypatch, shared):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.delenv('RIGMETRIC_AUTH', raising=False)
    monkeypatch.setenv('RIGMETRIC_MULTI_USER', 'false')
    monkeypatch.setenv('RIGMETRIC_SHARED_SECRET', 'true' if shared else 'false')
    monkeypatch.setenv('RIGMETRIC_ACCESS_PASSWORD', PASSWORD)
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '600')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    return main.Create_App()


@pytest_asyncio.fixture
async def open_app(database_url, monkeypatch):
    application = await Start(database_url, monkeypatch, shared=False)
    async with Run_App(application):
        async with application.state.pool.connection() as conn:   # the database is shared by the whole run: start without a token
            await conn.execute('DELETE FROM access_tokens')
            await conn.commit()
        yield application


@pytest_asyncio.fixture
async def shared_app(database_url, monkeypatch):
    application = await Start(database_url, monkeypatch, shared=True)
    async with Run_App(application):
        async with application.state.pool.connection() as conn:   # the database is shared by the whole run: start without a token
            await conn.execute('DELETE FROM access_tokens')
            await conn.commit()
        yield application


def Client(app, **kw):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t', **kw)


def Bearer(token):
    return {'Authorization': f'Bearer {token}'}


async def test_open_mode_serves_the_web_interface_without_a_password_but_scripts_need_the_token(open_app):
    async with Client(open_app) as c:
        assert (await c.get('/api/auth/status')).json() == {'auth': 'off', 'mode': 'open', 'setup_required': False}
        assert (await c.get('/api/hosts')).status_code == 401   # a script with no token
        assert (await c.get('/api/hosts', headers={'Sec-Fetch-Site': 'cross-site'})).status_code == 401   # a page on another site
        assert (await c.get('/api/hosts', headers=BROWSER)).status_code == 200
        me = (await c.get('/api/auth/me', headers=BROWSER)).json()
        assert me['multi_user'] is False and me['role'] == 'admin' and me['via'] == 'browser'
        assert (await c.post('/api/plans', json={'name': 'p', 'steps': [{'test': 'speed.short'}]}, headers={'Sec-Fetch-Site': 'same-origin'})).status_code == 403   # a change still needs X-RigMetric-Client


async def test_tokens_have_names_are_listed_without_their_secret_and_can_be_reset_or_removed(open_app):
    async with Client(open_app) as c:
        assert (await c.get('/api/access-tokens', headers=BROWSER)).json() == []
        assert (await c.post('/api/access-tokens', json={'name': ' '}, headers=BROWSER)).status_code == 422   # a token needs a name
        first = await Make_Token_With(c, BROWSER, 'Claude Code')
        assert first.startswith('rma_')
        assert (await c.post('/api/access-tokens', json={'name': 'claude code'}, headers=BROWSER)).status_code == 409   # names are unique
        second = await Make_Token_With(c, BROWSER, 'Watcher')
        assert (await c.get('/api/hosts', headers=Bearer(first))).status_code == 200
        listed = (await c.get('/api/access-tokens', headers=BROWSER)).json()
        assert sorted(t['name'] for t in listed) == ['Claude Code', 'Watcher']
        assert all(set(t) == {'id', 'name', 'created_at', 'last_used'} for t in listed)   # names and dates only, never the secret
        async with open_app.state.pool.connection() as conn:
            hashes = [r['token_hash'] for r in await (await conn.execute("SELECT token_hash FROM access_tokens WHERE name IN ('Claude Code', 'Watcher')")).fetchall()]
        assert len(hashes) == 2 and first not in hashes and second not in hashes   # only hashes are kept
        by_name = {t['name']: t['id'] for t in listed}
        assert (await c.patch(f"/api/access-tokens/{by_name['Watcher']}", json={'name': 'claude code'}, headers=BROWSER)).status_code == 409   # another token already has that name
        assert (await c.patch(f"/api/access-tokens/{by_name['Watcher']}", json={'name': ' '}, headers=BROWSER)).status_code == 422
        renamed = await c.patch(f"/api/access-tokens/{by_name['Watcher']}", json={'name': 'Poller'}, headers=BROWSER)
        assert renamed.status_code == 200 and renamed.json()['name'] == 'Poller'
        assert (await c.get('/api/hosts', headers=Bearer(second))).status_code == 200   # the secret is unchanged by a rename
        assert (await c.patch('/api/access-tokens/00000000-0000-0000-0000-000000000000', json={'name': 'x'}, headers=BROWSER)).status_code == 404
        audit = (await c.get('/api/audit?limit=500', headers=BROWSER)).json()
        assert any(a['action'] == 'access_token.renamed' and a['target'] == 'Poller' and a['detail']['from'] == 'Watcher' for a in audit)
        reset = await c.post(f"/api/access-tokens/{by_name['Claude Code']}/reset", headers=BROWSER)
        assert reset.status_code == 200 and reset.json()['name'] == 'Claude Code'
        assert (await c.get('/api/hosts', headers=Bearer(first))).status_code == 401   # the old secret stops at once
        assert (await c.get('/api/hosts', headers=Bearer(reset.json()['token']))).status_code == 200
        assert (await c.delete(f"/api/access-tokens/{by_name['Watcher']}", headers=BROWSER)).status_code == 204
        assert (await c.get('/api/hosts', headers=Bearer(second))).status_code == 401
        assert [t['name'] for t in (await c.get('/api/access-tokens', headers=BROWSER)).json()] == ['Claude Code']
        assert (await c.post(f"/api/access-tokens/{by_name['Watcher']}/reset", headers=BROWSER)).status_code == 404   # a removed token cannot be reset
        assert (await c.get('/api/access-tokens', headers=Bearer(reset.json()['token']))).status_code == 200   # a token can manage tokens, like an administrator


async def Make_Token_With(c, headers, name='test token'):
    r = await c.post('/api/access-tokens', json={'name': name}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()['token']


async def test_no_accounts_exist_in_single_user_mode_and_nothing_records_who_queued(open_app):
    async with open_app.state.pool.connection() as conn:
        await conn.execute("INSERT INTO hosts (name) VALUES ('single-host') ON CONFLICT DO NOTHING")
        host = (await (await conn.execute("SELECT id FROM hosts WHERE name = 'single-host'")).fetchone())['id']
        await conn.commit()
    async with Client(open_app) as c:
        assert (await c.get('/api/users', headers=BROWSER)).status_code == 404
        assert (await c.get('/api/auth/tokens', headers=BROWSER)).json() == []
        assert (await c.post('/api/auth/setup', json={'username': 'x', 'password': 'a long enough password'}, headers=BROWSER)).status_code == 409
        assert (await c.post('/api/auth/login', json={'password': PASSWORD}, headers=BROWSER)).status_code == 409
        job = await c.post('/api/jobs', json={'host_id': str(host), 'steps': [{'test': 'speed.short'}]}, headers=BROWSER)
        assert job.status_code == 201, job.text
        assert job.json()['created_by_id'] == DEFAULT_USER_ID   # everything is owned by the default user
        audit = (await c.get('/api/audit', headers=BROWSER)).json()
        assert 'job.queued' in [a['action'] for a in audit]   # the audit log runs in every mode
        assert {(a['username'], a['channel']) for a in audit if a['action'] == 'job.queued' and a['target'] == str(job.json()['id'])} == {('default', 'web')}


async def test_the_audit_log_says_when_the_api_was_used_and_which_token_did_it(open_app, monkeypatch):
    async with Client(open_app) as c:
        token = await Make_Token_With(c, BROWSER, 'audit-watcher')
        for _ in range(3):
            assert (await c.get('/api/hosts', headers=Bearer(token))).status_code == 200
        audit = (await c.get('/api/audit?limit=500', headers=BROWSER)).json()
        used = [a for a in audit if a['action'] == 'api.used' and a['token_name'] == 'audit-watcher']
        assert len(used) == 1 and used[0]['channel'] == 'api' and used[0]['target'] == '/api/hosts'   # first use is noted, a busy poller is not logged every time
        generated = [a for a in audit if a['action'] == 'access_token.generated' and a['target'] == 'audit-watcher']
        assert generated and generated[0]['channel'] == 'web' and generated[0]['token_name'] is None
        async with open_app.state.pool.connection() as conn:
            await conn.execute("INSERT INTO hosts (name) VALUES ('audit-host') ON CONFLICT DO NOTHING")
            host = (await (await conn.execute("SELECT id FROM hosts WHERE name = 'audit-host'")).fetchone())['id']
            await conn.commit()
        job = await c.post('/api/jobs', json={'host_id': str(host), 'steps': [{'test': 'speed.short'}]}, headers={**Bearer(token), 'X-RigMetric-Client': 'test'})
        assert job.status_code == 201, job.text
        audit = (await c.get('/api/audit?limit=500', headers=BROWSER)).json()
        queued = [a for a in audit if a['action'] == 'job.queued' and a['target'] == str(job.json()['id'])]
        assert queued and queued[0]['token_name'] == 'audit-watcher' and queued[0]['channel'] == 'api'   # every change names its token


async def test_mcp_needs_the_api_token_even_when_the_web_interface_is_open(open_app):
    async with Client(open_app) as web:
        token = await Make_Token_With(web, BROWSER)
    served = Served(main.Create_App())
    await served.Start()
    body = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'list_tests', 'arguments': {}}}
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            assert (await c.post(served.url + '/mcp/', headers={**MCP_HEADERS, **BROWSER}, json=body)).status_code == 401   # the web interface never drives MCP
            assert (await c.post(served.url + '/mcp/', headers={**MCP_HEADERS, **Bearer(token)}, json=body)).status_code == 200
            init = {'jsonrpc': '2.0', 'id': 2, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}}}
            assert (await c.post(served.url + '/mcp/', headers={**MCP_HEADERS, **Bearer(token)}, json=init)).status_code == 200
    finally:
        await served.Stop()
    async with Client(open_app) as web:
        audit = (await web.get('/api/audit?limit=500', headers=BROWSER)).json()
    mcp = [(a['action'], a['target'], a['channel'], a['token_name']) for a in audit if a['channel'] == 'mcp']
    assert ('mcp.call', 'list_tests', 'mcp', 'test token') in mcp and ('mcp.connected', None, 'mcp', 'test token') in mcp   # when MCP was used, and by which token


async def test_shared_secret_mode_asks_for_one_password_and_keeps_a_session(shared_app):
    async with Client(shared_app) as c:
        assert (await c.get('/api/auth/status')).json() == {'auth': 'on', 'mode': 'shared', 'setup_required': False}
        assert (await c.get('/api/hosts', headers=BROWSER)).status_code == 401   # looking like a browser is not enough here
        assert (await c.post('/api/auth/login', json={'password': 'wrong'})).status_code == 401
        ok = await c.post('/api/auth/login', json={'password': PASSWORD})
        assert ok.status_code == 200 and 'rigmetric_session' in ok.cookies
        assert (await c.get('/api/hosts')).status_code == 200
        me = (await c.get('/api/auth/me')).json()
        assert me['via'] == 'session' and me['multi_user'] is False
        assert (await c.post('/api/plans', json={'name': 'p', 'steps': [{'test': 'speed.short'}]})).status_code == 403   # a change needs X-RigMetric-Client
        token = await Make_Token_With(c, {'X-RigMetric-Client': 'test'}, 'shared-mode token')
        assert (await c.post('/api/auth/logout', headers={'X-RigMetric-Client': 'test'})).status_code == 200
        assert (await c.get('/api/hosts')).status_code == 401
    async with Client(shared_app) as other:
        assert (await other.get('/api/hosts', headers=Bearer(token))).status_code == 200   # the token works without the session
    async with Client(shared_app) as c:
        await c.post('/api/auth/login', json={'password': PASSWORD})
        audit_actions = [a['action'] for a in (await c.get('/api/audit')).json()]
        assert {'login', 'login.failed', 'logout', 'access_token.generated'} <= set(audit_actions)


@pytest.mark.parametrize('password', ['', 'short'])
def test_shared_secret_mode_refuses_to_start_without_a_usable_password(monkeypatch, password):
    monkeypatch.delenv('RIGMETRIC_AUTH', raising=False)
    monkeypatch.setenv('RIGMETRIC_MULTI_USER', 'false')
    monkeypatch.setenv('RIGMETRIC_SHARED_SECRET', 'true')
    monkeypatch.setenv('RIGMETRIC_ACCESS_PASSWORD', password)
    with pytest.raises(RuntimeError, match='access password'):
        auth.Check_AuthConfig()


def test_the_mode_follows_the_environment(monkeypatch):
    monkeypatch.delenv('RIGMETRIC_AUTH', raising=False)
    for multi, shared, mode in (('true', 'true', 'multi'), ('true', 'false', 'multi'), ('false', 'true', 'shared'), ('false', 'false', 'open'), ('', '', 'open')):
        monkeypatch.setenv('RIGMETRIC_MULTI_USER', multi)
        monkeypatch.setenv('RIGMETRIC_SHARED_SECRET', shared)
        assert auth.Get_AuthMode() == mode
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    assert auth.Get_AuthMode() == 'off'


async def test_the_default_user_owns_everything_and_its_name_can_change_without_touching_the_data(open_app):
    async with open_app.state.pool.connection() as conn:
        user = await (await conn.execute('SELECT username, display_name, disabled FROM users WHERE id = %s', (DEFAULT_USER_ID,))).fetchone()
        assert user['username'] == 'default' and user['disabled'] is True   # locked until accounts are turned on and setup claims it
        await conn.execute("INSERT INTO hosts (name) VALUES ('owner-host') ON CONFLICT DO NOTHING")
        host = (await (await conn.execute("SELECT id FROM hosts WHERE name = 'owner-host'")).fetchone())['id']
        await conn.commit()
    async with Client(open_app) as c:
        job = (await c.post('/api/jobs', json={'host_id': str(host), 'steps': [{'test': 'speed.short'}]}, headers=BROWSER)).json()
        plan = (await c.post('/api/plans', json={'name': 'owned plan', 'steps': [{'test': 'speed.short'}]}, headers=BROWSER)).json()
        assert job['created_by_id'] == plan['created_by_id'] == DEFAULT_USER_ID
        assert (await c.get('/api/user-names', headers=BROWSER)).json()[DEFAULT_USER_ID] == 'Default'
    async with open_app.state.pool.connection() as conn:   # a new name: the rows still point at the same id
        await conn.execute("UPDATE users SET display_name = 'Me at home' WHERE id = %s", (DEFAULT_USER_ID,))
        await conn.commit()
    async with Client(open_app) as c:
        assert (await c.get('/api/user-names', headers=BROWSER)).json()[DEFAULT_USER_ID] == 'Me at home'
        assert (await c.get('/api/jobs', headers=BROWSER)).json()[0]['created_by_id'] == DEFAULT_USER_ID
    async with open_app.state.pool.connection() as conn:
        await conn.execute("UPDATE users SET display_name = 'Default' WHERE id = %s", (DEFAULT_USER_ID,))
        await conn.commit()
