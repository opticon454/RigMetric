"""Personal tokens in multi-user mode: an administrator may make a token that controls the whole system or only what its owner created; everyone else's tokens control only what they created."""
import httpx

from tests.test_auth import app, Client, Make_User, Sign_In  # noqa: F401  (fixtures and helpers)

CSRF = {'X-RigMetric-Client': 'test'}


def Bearer(token):
    return {'Authorization': f'Bearer {token}', **CSRF}


async def Token_For(app, username, scope=None, name='scoped'):
    session = await Sign_In(app, username)
    async with session:
        body = {'name': name}
        if scope:
            body['scope'] = scope
        r = await session.post('/api/auth/tokens', json=body)
        assert r.status_code == 201, r.text
        return r.json()


async def Add_Host(app, name):
    async with app.state.pool.connection() as conn:
        await conn.execute('INSERT INTO hosts (name) VALUES (%s) ON CONFLICT DO NOTHING', (name,))
        row = await (await conn.execute('SELECT id FROM hosts WHERE name = %s', (name,))).fetchone()
        await conn.commit()
    return str(row['id'])


async def test_an_administrator_chooses_whole_system_or_own_items_and_others_get_own_items_only(app):
    await Make_User(app, 'scope-admin', 'admin')
    await Make_User(app, 'scope-op', 'operator')
    admin_default = await Token_For(app, 'scope-admin', name='admin default')
    admin_own = await Token_For(app, 'scope-admin', 'user', 'admin own')
    op_default = await Token_For(app, 'scope-op', name='op default')
    assert admin_default['scope'] == 'system' and admin_own['scope'] == 'user' and op_default['scope'] == 'user'
    op = await Sign_In(app, 'scope-op')
    async with op:
        denied = await op.post('/api/auth/tokens', json={'name': 'greedy', 'scope': 'system'})
        assert denied.status_code == 403   # only an administrator can make a token that controls the system
        assert (await op.post('/api/auth/tokens', json={'name': 'bad', 'scope': 'everything'})).status_code == 422
        listed = (await op.get('/api/auth/tokens')).json()
        assert {t['name']: t['scope'] for t in listed if t['name'] == 'op default'} == {'op default': 'user'}


async def test_a_limited_token_changes_only_what_its_owner_created_and_never_administers(app):
    await Make_User(app, 'lim-admin', 'admin')
    await Make_User(app, 'lim-other', 'operator')
    host = await Add_Host(app, 'scope-host')
    system = await Token_For(app, 'lim-admin', 'system', 'lim system')
    limited = await Token_For(app, 'lim-admin', 'user', 'lim own')
    other = await Token_For(app, 'lim-other', name='lim other')
    async with Client(app) as c:
        mine = (await c.post('/api/jobs', json={'host_id': host, 'steps': [{'test': 'speed.short'}]}, headers=Bearer(limited['token']))).json()['id']
        theirs = (await c.post('/api/jobs', json={'host_id': host, 'steps': [{'test': 'speed.short'}]}, headers=Bearer(other['token']))).json()['id']
        assert (await c.post(f'/api/jobs/{theirs}/cancel', headers=Bearer(limited['token']))).status_code == 403   # someone else's job
        assert (await c.post(f'/api/jobs/{mine}/cancel', headers=Bearer(limited['token']))).status_code == 200   # its owner's own
        assert (await c.post(f'/api/jobs/{mine}/cancel', headers=Bearer(other['token']))).status_code == 403   # and the other way round
        assert (await c.post('/api/hosts', json={'name': 'new-host'}, headers=Bearer(limited['token']))).status_code == 403   # administration, although its owner is an admin
        assert (await c.get('/api/users', headers=Bearer(limited['token']))).status_code == 403
        assert (await c.post('/api/auth/tokens', json={'name': 'escape', 'scope': 'system'}, headers=Bearer(limited['token']))).status_code == 403   # it cannot lift its own limit
        assert (await c.post(f"/api/auth/tokens/{limited['id']}/reset", headers=Bearer(limited['token']))).status_code == 403
        assert (await c.get('/api/hosts', headers=Bearer(limited['token']))).status_code == 200   # reading follows the role
        assert (await c.post(f'/api/jobs/{theirs}/cancel', headers=Bearer(system['token']))).status_code == 200   # a system token acts with the admin role
        assert (await c.post('/api/hosts', json={'name': 'scope-new-host'}, headers=Bearer(system['token']))).status_code == 201


async def test_a_token_can_be_renamed_by_its_owner_only(app):
    await Make_User(app, 'ren-one', 'operator')
    await Make_User(app, 'ren-two', 'operator')
    mine = await Token_For(app, 'ren-one', name='old name')
    other = await Token_For(app, 'ren-two', name='not yours')
    one = await Sign_In(app, 'ren-one')
    async with one:
        r = await one.patch(f"/api/auth/tokens/{mine['id']}", json={'name': 'new name'})
        assert r.status_code == 200 and r.json()['name'] == 'new name'
        assert (await one.patch(f"/api/auth/tokens/{other['id']}", json={'name': 'taken'})).status_code == 404   # someone else's token
        assert (await one.patch(f"/api/auth/tokens/{mine['id']}", json={'name': ''})).status_code == 422
        assert 'new name' in [t['name'] for t in (await one.get('/api/auth/tokens')).json()]


async def test_a_token_can_be_reset_and_the_audit_log_names_it(app):
    await Make_User(app, 'reset-op', 'operator')
    made = await Token_For(app, 'reset-op', name='reset me')
    session = await Sign_In(app, 'reset-op')
    async with session:
        reset = await session.post(f"/api/auth/tokens/{made['id']}/reset")
        assert reset.status_code == 200 and reset.json()['token'] != made['token'] and reset.json()['scope'] == 'user'
    async with Client(app) as c:
        assert (await c.get('/api/hosts', headers=Bearer(made['token']))).status_code == 401   # the old secret is dead
        assert (await c.get('/api/hosts', headers=Bearer(reset.json()['token']))).status_code == 200
    admin_session = await Make_User(app, 'reset-admin', 'admin')
    admin = await Sign_In(app, 'reset-admin')
    async with admin:
        audit = (await admin.get('/api/audit?limit=500&username=reset-op')).json()
    used = [a for a in audit if a['action'] == 'api.used' and a['token_name'] == 'reset me']
    assert used and used[0]['channel'] == 'api'
    assert any(a['action'] == 'token.reset' and a['target'] == 'reset me' for a in audit)
