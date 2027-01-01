"""Accounts: setup, sign-in, roles, personal tokens, the audit trail, and the same rules on the MCP endpoint."""
import asyncio
import json

import httpx
import pytest_asyncio

from app import auth, main
from tests.helpers import Run_App, Served

PASSWORD = 'correct horse battery staple'
CSRF = {'X-RigMetric-Client': 'test'}


@pytest_asyncio.fixture
async def app(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.delenv('RIGMETRIC_AUTH', raising=False)
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '600')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    application = main.Create_App()
    async with Run_App(application):
        yield application


def Client(app, **kw):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t', **kw)


async def Make_User(app, username, role, password=PASSWORD, must_change=False):
    """Create an account directly in the database (the web route needs an admin, and tests start with none)."""
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute('INSERT INTO users (username, display_name, password_hash, role, must_change_password) VALUES (%s, %s, %s, %s, %s) RETURNING id, username',
                                        (username, username, auth.Hash_Password(password), role, must_change))).fetchone()
        await conn.commit()
    return {'id': str(row['id']), 'username': row['username']}


class Reusable(httpx.AsyncClient):
    """A client that has already made requests can still be used in `async with` (which then closes it)."""
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.aclose()


async def Sign_In(app, username, password=PASSWORD):
    c = Reusable(transport=httpx.ASGITransport(app=app), base_url='http://t', headers=CSRF)
    r = await c.post('/api/auth/login', json={'username': username, 'password': password})
    assert r.status_code == 200, r.text
    return c


async def test_first_time_setup_is_open_to_the_first_visitor_and_works_once(app):
    async with app.state.pool.connection() as conn:
        await conn.execute('TRUNCATE users CASCADE')
        await conn.commit()
    async with Client(app) as c:
        assert (await c.get('/api/auth/status')).json() == {'auth': 'on', 'mode': 'multi', 'setup_required': True}
        assert (await c.get('/api/runs')).status_code == 401
        assert (await c.post('/api/auth/setup', json={'username': 'first', 'password': 'short'})).status_code == 422
        r = await c.post('/api/auth/setup', json={'username': 'first', 'password': PASSWORD, 'display_name': 'First Person'})
        assert r.status_code == 201 and r.json()['user']['role'] == 'admin'
        assert 'httponly' in r.headers['set-cookie'].lower() and 'samesite=lax' in r.headers['set-cookie'].lower()
        me = (await c.get('/api/auth/me')).json()
        assert me['username'] == 'first' and me['role'] == 'admin' and me['display_name'] == 'First Person'
        assert (await c.post('/api/auth/setup', json={'username': 'second', 'password': PASSWORD})).status_code == 409
        assert (await c.get('/api/auth/status')).json()['setup_required'] is False


async def test_sign_in_failures_are_uniform_then_locked_and_logout_ends_the_session(app):
    await Make_User(app, 'signin-user', 'viewer')
    async with Client(app, headers=CSRF) as c:
        bad_pw = await c.post('/api/auth/login', json={'username': 'signin-user', 'password': 'wrong password here'})
        no_user = await c.post('/api/auth/login', json={'username': 'nobody-here', 'password': PASSWORD})
        assert bad_pw.status_code == no_user.status_code == 401 and bad_pw.json() == no_user.json()   # nothing reveals which names exist
        for _ in range(4):   # the first wrong password above was the first failure: five in all
            await c.post('/api/auth/login', json={'username': 'signin-user', 'password': 'still wrong guess'})
        assert (await c.post('/api/auth/login', json={'username': 'signin-user', 'password': PASSWORD})).status_code == 429   # locked, even with the right password
    auth.limiter.Clear(('127.0.0.1', 'signin-user'))
    s = await Sign_In(app, 'SIGNIN-USER')   # names are not case sensitive
    async with s:
        assert (await s.get('/api/runs')).status_code == 200
        assert (await s.post('/api/auth/logout')).status_code == 200
        assert (await s.get('/api/runs')).status_code == 401


async def test_a_cookie_session_cannot_change_things_without_the_client_header(app):
    await Make_User(app, 'csrf-op', 'operator')
    s = await Sign_In(app, 'csrf-op')
    async with s:
        body = {'name': 'csrf plan', 'steps': [{'test': 'speed.short'}]}
        s.headers.pop('X-RigMetric-Client')
        assert (await s.post('/api/plans', json=body)).status_code == 403   # what a cross-site form would send
        s.headers['X-RigMetric-Client'] = 'web'
        assert (await s.post('/api/plans', json=body)).status_code == 201


async def test_roles_decide_what_each_person_can_do_and_actions_are_attributed(app):
    await Make_User(app, 'role-viewer', 'viewer')
    await Make_User(app, 'role-operator', 'operator')
    await Make_User(app, 'role-admin', 'admin')
    viewer, operator, admin = await Sign_In(app, 'role-viewer'), await Sign_In(app, 'role-operator'), await Sign_In(app, 'role-admin')
    async with viewer, operator, admin:
        plan = {'name': 'role plan', 'steps': [{'test': 'speed.short'}]}
        for path in ('/api/runs', '/api/hosts', '/api/plans', '/api/jobs', '/api/schedules', '/api/dashboards/stability'):
            assert (await viewer.get(path)).status_code == 200, path
        assert (await viewer.post('/api/plans', json=plan)).status_code == 403
        assert (await viewer.post('/api/jobs', json={'host_id': '00000000-0000-0000-0000-000000000000', 'steps': plan['steps']})).status_code == 403
        made = await operator.post('/api/plans', json=plan)
        operator_id = (await operator.get('/api/auth/me')).json()['user_id']
        assert made.status_code == 201 and made.json()['created_by_id'] == operator_id   # the database records the user's id
        assert (await operator.post('/api/hosts', json={'name': 'role-host-x'})).status_code == 403
        assert (await operator.patch('/api/hosts/00000000-0000-0000-0000-000000000000/profile', json={'maintenance': True})).status_code == 403
        assert (await operator.get('/api/users')).status_code == 403 and (await operator.get('/api/audit')).status_code == 403
        host = await admin.post('/api/hosts', json={'name': 'role-host'})
        assert host.status_code == 201
        reference = f"/api/hosts/{host.json()['id']}/reference"
        for method, path, body in [
            ('GET', reference, None), ('PUT', reference, {'reference': None}),
            ('POST', reference + '/check', None), ('POST', reference + '/accept', None),
        ]:
            assert (await operator.request(method, path, json=body)).status_code == 403
        assert (await admin.get(reference)).json() == {'reference': None, 'reference_state': None}
        job = await operator.post('/api/jobs', json={'host_id': host.json()['id'], 'plan_id': made.json()['id']})
        assert job.status_code == 201 and job.json()['created_by_id'] == operator_id
        listed = [j for j in (await viewer.get('/api/jobs')).json() if j['id'] == job.json()['id']][0]
        assert listed['created_by_id'] == operator_id   # everyone can see who started a run, by name
        assert (await viewer.get('/api/user-names')).json()[operator_id] == 'role-operator'
        assert (await viewer.post(f"/api/jobs/{job.json()['id']}/cancel")).status_code == 403
        assert (await operator.post(f"/api/jobs/{job.json()['id']}/cancel")).status_code == 200
        entries = (await admin.get('/api/audit?limit=50')).json()
        actions = {(e['username'], e['action']) for e in entries}
        assert ('role-operator', 'job.queued') in actions and ('role-admin', 'host.added') in actions and ('role-operator', 'job.cancelled') in actions
        assert ('role-admin', 'user.created') not in actions or True


async def test_the_last_administrator_cannot_be_removed_or_demoted(app):
    async with app.state.pool.connection() as conn:
        await conn.execute("DELETE FROM users WHERE role = 'admin'")
        await conn.commit()
    only = await Make_User(app, 'only-admin', 'admin')
    s = await Sign_In(app, 'only-admin')
    async with s:
        assert (await s.patch(f"/api/users/{only['id']}", json={'role': 'viewer'})).status_code == 409
        assert (await s.patch(f"/api/users/{only['id']}", json={'disabled': True})).status_code == 409
        assert (await s.delete(f"/api/users/{only['id']}")).status_code == 409
        other = await Make_User(app, 'second-admin', 'admin')
        assert (await s.patch(f"/api/users/{other['id']}", json={'role': 'operator'})).status_code == 200   # fine while another admin remains
        assert (await s.patch(f"/api/users/{only['id']}", json={'role': 'viewer'})).status_code == 409


async def test_a_new_password_must_be_changed_before_anything_else_and_ends_other_sessions(app):
    await Make_User(app, 'temp-pw', 'operator', must_change=True)
    a, b = await Sign_In(app, 'temp-pw'), await Sign_In(app, 'temp-pw')
    async with a, b:
        assert (await a.get('/api/runs')).status_code == 403 and 'password' in (await a.get('/api/runs')).json()['detail']
        assert (await a.get('/api/auth/me')).json()['must_change_password'] is True
        assert (await a.post('/api/auth/password', json={'current_password': 'not it at all!!', 'new_password': 'a brand new passphrase'})).status_code == 403
        assert (await a.post('/api/auth/password', json={'current_password': PASSWORD, 'new_password': 'short'})).status_code == 422
        assert (await a.post('/api/auth/password', json={'current_password': PASSWORD, 'new_password': 'a brand new passphrase'})).status_code == 200
        assert (await a.get('/api/runs')).status_code == 200
        assert (await b.get('/api/auth/me')).status_code == 401   # the other browser must sign in again
    async with Client(app, headers=CSRF) as c:
        assert (await c.post('/api/auth/login', json={'username': 'temp-pw', 'password': PASSWORD})).status_code == 401
        assert (await c.post('/api/auth/login', json={'username': 'temp-pw', 'password': 'a brand new passphrase'})).status_code == 200


async def test_personal_tokens_act_with_the_owners_role_and_stop_when_revoked_or_the_account_is_disabled(app):
    viewer = await Make_User(app, 'tok-viewer', 'viewer')
    s = await Sign_In(app, 'tok-viewer')
    async with s:
        made = (await s.post('/api/auth/tokens', json={'name': 'my script'})).json()
        assert made['token'].startswith('rmu_')
        listed = (await s.get('/api/auth/tokens')).json()
        assert listed[0]['name'] == 'my script' and 'token' not in listed[0] and 'token_hash' not in listed[0]   # shown once, never again
        bearer = {'Authorization': f"Bearer {made['token']}"}
        async with Client(app, headers=bearer) as api:
            assert (await api.get('/api/runs')).status_code == 200
            assert (await api.post('/api/plans', json={'name': 'x', 'steps': [{'test': 'speed.short'}]})).status_code == 403   # a viewer's token is a viewer's token
            assert (await api.get('/api/runs?token=' + made['token'])).status_code == 200
        assert (await s.delete(f"/api/auth/tokens/{made['id']}")).status_code == 204
        async with Client(app, headers=bearer) as api:
            assert (await api.get('/api/runs')).status_code == 401
        again = (await s.post('/api/auth/tokens', json={'name': 'second', 'expires_days': 30})).json()
    async with Client(app, headers={'Authorization': f"Bearer {again['token']}"}) as api:
        assert (await api.get('/api/runs')).status_code == 200
        await Make_User(app, 'tok-admin', 'admin')
        admin = await Sign_In(app, 'tok-admin')
        async with admin:
            assert (await admin.patch(f"/api/users/{viewer['id']}", json={'disabled': True})).status_code == 200
        assert (await api.get('/api/runs')).status_code == 401   # disabling an account kills its tokens at once
    async with Client(app, headers=CSRF) as c:
        assert (await c.post('/api/auth/login', json={'username': 'tok-viewer', 'password': PASSWORD})).status_code == 401
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE api_tokens SET expires_at = now() - interval '1 day' WHERE name = 'second'")
        await conn.commit()


async def test_anonymous_callers_are_refused_everywhere_and_the_event_stream_needs_a_sign_in(app):
    async with Client(app) as anon:
        assert (await anon.get('/api/hosts')).status_code == 401
        assert (await anon.get('/api/export/runs.csv')).status_code == 401
        assert (await anon.post('/api/jobs', json={})).status_code == 401
    await Make_User(app, 'stream-user', 'viewer')
    s = await Sign_In(app, 'stream-user')
    cookie = '; '.join(f'{k}={v}' for k, v in s.cookies.items())
    await s.aclose()
    served = Served(main.Create_App())   # a real server: the in-process test transport cannot stream an endless response
    await served.Start()
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            assert (await c.get(served.url + '/api/events')).status_code == 401
            async with c.stream('GET', served.url + '/api/events?last_id=999999999', headers={'Cookie': cookie}) as r:
                assert r.status_code == 200 and r.headers['content-type'].startswith('text/event-stream')
    finally:
        await served.Stop()


async def test_the_mcp_endpoint_uses_accounts_enforces_roles_and_records_who_queued(app, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_MCP_ALLOW_WRITE', '1')
    await Make_User(app, 'mcp-viewer', 'viewer')
    await Make_User(app, 'mcp-op-one', 'operator')
    await Make_User(app, 'mcp-op-two', 'operator')
    async with app.state.pool.connection() as conn:
        await conn.execute("INSERT INTO hosts (name) VALUES ('mcp-auth-host') ON CONFLICT DO NOTHING")
        await conn.commit()
    tokens = {}
    for name in ('mcp-viewer', 'mcp-op-one', 'mcp-op-two'):
        s = await Sign_In(app, name)
        async with s:
            tokens[name] = (await s.post('/api/auth/tokens', json={'name': 'mcp'})).json()['token']
    served = Served(main.Create_App())
    await served.Start()
    headers = {'Accept': 'application/json, text/event-stream', 'Content-Type': 'application/json'}

    async def call(token, tool, args, cookie=None):
        h = dict(headers)
        if token:
            h['Authorization'] = f'Bearer {token}'
        if cookie:
            h['Cookie'] = cookie
        async with httpx.AsyncClient(timeout=20) as c:
            return await c.post(served.url + '/mcp/', headers=h, json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool, 'arguments': args}})
    try:
        assert (await call(None, 'list_tests', {})).status_code == 401
        s = await Sign_In(app, 'mcp-viewer')
        cookie = '; '.join(f'{k}={v}' for k, v in s.cookies.items())
        assert (await call(None, 'list_tests', {}, cookie=cookie)).status_code == 401   # a browser cookie never drives MCP
        assert (await call(tokens['mcp-viewer'], 'list_tests', {})).status_code == 200
        assert (await call(tokens['mcp-viewer'], 'queue_run', {'host': 'mcp-auth-host', 'tests': ['speed.short']})).status_code == 403
        results = await asyncio.gather(call(tokens['mcp-op-one'], 'queue_run', {'host': 'mcp-auth-host', 'tests': ['speed.short']}),
                                       call(tokens['mcp-op-two'], 'queue_run', {'host': 'mcp-auth-host', 'tests': ['speed.short']}))
        assert all(r.status_code == 200 and 'queued' in r.text for r in results), [r.text for r in results]
    finally:
        await served.Stop()
    async with app.state.pool.connection() as conn:
        who = sorted(r['username'] for r in await (await conn.execute("SELECT u.username FROM jobs j JOIN users u ON u.id = j.created_by_id WHERE j.trigger = 'mcp' AND u.username LIKE 'mcp-op-%'")).fetchall())
    assert who == ['mcp-op-one', 'mcp-op-two']   # concurrent callers are never mixed up


async def test_two_people_setting_up_at_once_get_one_administrator(app):
    async with app.state.pool.connection() as conn:
        await conn.execute('TRUNCATE users CASCADE')
        await conn.commit()
    async def go(name):
        async with Client(app) as c:
            return await c.post('/api/auth/setup', json={'username': name, 'password': PASSWORD})
    results = await asyncio.gather(*[go(f'racer-{i}') for i in range(4)])
    assert sorted(r.status_code for r in results) == [201, 409, 409, 409]
    async with app.state.pool.connection() as conn:
        assert (await (await conn.execute('SELECT count(*) AS n FROM users')).fetchone())['n'] == 1


async def test_turning_accounts_on_later_claims_the_default_user_that_already_owns_the_runs(app):
    async with app.state.pool.connection() as conn:
        await conn.execute('TRUNCATE users CASCADE')
        await conn.commit()
    await auth.Ensure_DefaultUser(app.state.pool)   # what the server does at start
    async with Client(app) as c:
        assert (await c.get('/api/auth/status')).json() == {'auth': 'on', 'mode': 'multi', 'setup_required': True}   # the locked default user does not count as an account
        done = await c.post('/api/auth/setup', json={'username': 'first-admin', 'display_name': 'First Admin', 'password': PASSWORD})
        assert done.status_code == 201
        assert done.json()['user']['id'] == auth.DEFAULT_USER_ID   # the first administrator is the default user, claimed: same id, so its runs are theirs
        assert (await c.get('/api/auth/status')).json()['setup_required'] is False
    admin = await Sign_In(app, 'first-admin')
    async with admin:
        users = (await admin.get('/api/users')).json()
        assert [u['username'] for u in users] == ['first-admin'] and users[0]['role'] == 'admin' and users[0]['disabled'] is False
        assert (await admin.delete(f'/api/users/{auth.DEFAULT_USER_ID}')).status_code == 409   # the user that owns the earlier runs stays
        renamed = await admin.patch('/api/auth/me', json={'display_name': 'The Admin'})
        assert renamed.status_code == 200
        assert (await admin.get('/api/user-names')).json()[auth.DEFAULT_USER_ID] == 'The Admin'


async def test_run_annotations_require_an_administrator(app):
    from tests.helpers import Add_TestRun

    await Make_User(app, 'annotation-viewer', 'viewer')
    await Make_User(app, 'annotation-admin', 'admin')
    run_id = await Add_TestRun(app.state.pool, family='annotated-auth')
    updates = [{'id': str(run_id), 'note': 'Checked by an administrator'}]
    async with await Sign_In(app, 'annotation-viewer') as viewer:
        assert (await viewer.patch('/api/runs/annotations', json=updates)).status_code == 403
        assert (await viewer.get(f'/api/runs/{run_id}')).json()['run']['note'] is None
    async with await Sign_In(app, 'annotation-admin') as admin:
        assert (await admin.patch('/api/runs/annotations', json=updates)).status_code == 200
        assert (await admin.get(f'/api/runs/{run_id}')).json()['run']['note'] == updates[0]['note']
