"""Global recovery settings inherit safely and never expose access tokens."""
import asyncio
import json
import stat
import uuid

import httpx
import pytest
import pytest_asyncio
import psycopg
from psycopg.types.json import Jsonb

from app import main, recovery_settings, watchdog
from app.auth import Get_TokenHash
from tests.helpers import Run_App


@pytest_asyncio.fixture
async def app(database_url, monkeypatch, tmp_path):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '600')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    monkeypatch.setenv('RIGMETRIC_MANAGED_SECRETS_DIR', str(tmp_path / 'managed'))
    async def Wait_ForCancellation(*args):
        await asyncio.Event().wait()
    monkeypatch.setattr(main, 'Run_Watchdog', Wait_ForCancellation)
    application = main.Create_App()
    application.state.ha_transport = httpx.MockTransport(lambda request: httpx.Response(200, json=[]))
    async with Run_App(application):
        async with application.state.pool.connection() as conn:
            await conn.execute("DELETE FROM app_settings WHERE key='recovery'")
            await conn.execute("DELETE FROM hosts WHERE name LIKE 'recovery-%'")
            await conn.commit()
        yield application
        async with application.state.pool.connection() as conn:
            await conn.execute("DELETE FROM app_settings WHERE key='recovery'")
            await conn.execute("DELETE FROM hosts WHERE name LIKE 'recovery-%'")
            await conn.commit()


def Client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test')


async def Add_Host(app, profile):
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute("INSERT INTO hosts(name,profile,last_seen) VALUES (%s,%s,now()-interval '10 minutes') RETURNING id,name,profile", ('recovery-'+uuid.uuid4().hex, Jsonb(profile)))).fetchone()
        await conn.commit()
    return row


async def test_token_is_write_only_persistent_and_can_be_preserved_or_removed(app):
    secret = 'private-access-token-not-for-the-database'
    async with Client(app) as client:
        result = await client.put('/api/settings/recovery', json={'home_assistant': {'url': 'https://ha.example/', 'token': secret, 'notify': 'notify.phone'}})
        assert result.status_code == 200, result.text
        assert result.json()['home_assistant'] == {'url': 'https://ha.example', 'notify': 'phone', 'token_present': True}
        assert result.json()['power']['enabled'] is False and result.json()['power']['dry_run'] is True
        path = recovery_settings.Get_ManagedTokenPath()
        assert path.read_text() == secret and stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        result = await client.get('/api/settings/recovery')
        assert secret not in result.text and result.json()['home_assistant']['token_present']
        async with app.state.pool.connection() as conn:
            saved = await (await conn.execute("SELECT value FROM app_settings WHERE key='recovery'")).fetchone()
            audit = await (await conn.execute("SELECT detail FROM audit_log WHERE action='recovery_settings.updated'")).fetchall()
            events = await (await conn.execute("SELECT payload FROM events WHERE type='settings.updated'")).fetchall()
        assert secret not in json.dumps([saved, audit, events])
        assert (await client.put('/api/settings/recovery', json={'home_assistant': {'token': ''}})).json()['home_assistant']['token_present']
        assert path.read_text() == secret
        assert not (await client.put('/api/settings/recovery', json={'home_assistant': {'clear_token': True}})).json()['home_assistant']['token_present']
        assert not path.exists()


async def test_host_overrides_inherit_preserve_false_and_reset_without_losing_profile_data(app):
    host = await Add_Host(app, {'maintenance': True, 'power': {'url': 'http://old.example', 'token_secret': 'OLD_TOKEN', 'notify': 'old', 'entity': 'switch.host'}})
    async with Client(app) as client:
        result = await client.put('/api/settings/recovery', json={'home_assistant': {'url': 'http://ha.example'}, 'power': {'enabled': True, 'dry_run': True, 'entity': 'switch.default'}, 'watchdog': {'down_minutes': 8, 'allow_agent_only': True, 'probe': {'host': 'global.example', 'port': 22}}})
        assert result.status_code == 200
        result = await client.patch(f"/api/hosts/{host['id']}/profile", json={'power': {'enabled': False, 'dry_run': False}, 'watchdog': {'down_minutes': 2, 'allow_agent_only': False, 'probe': None}})
        assert result.status_code == 200, result.text
        assert result.json()['maintenance'] is True and result.json()['power']['token_secret'] == 'OLD_TOKEN'
        rows = (await client.get('/api/hosts')).json()
        effective = next(h['effective_recovery'] for h in rows if h['id'] == str(host['id']))
        assert effective['power']['enabled'] is False and effective['power']['dry_run'] is False
        assert effective['power']['entity'] == 'switch.default'
        assert effective['watchdog']['down_minutes'] == 2 and effective['watchdog']['allow_agent_only'] is False and effective['watchdog']['probe'] is None
        assert 'token_secret' not in effective['power'] and 'url' not in effective['power']
        assert (await client.patch(f"/api/hosts/{host['id']}/profile", json={'power': None, 'watchdog': None})).status_code == 200
        rows = (await client.get('/api/hosts')).json()
        effective = next(h['effective_recovery'] for h in rows if h['id'] == str(host['id']))
        assert effective['power']['enabled'] is True and effective['power']['dry_run'] is True
        assert effective['watchdog']['down_minutes'] == 8 and effective['watchdog']['probe']['host'] == 'global.example'


@pytest.mark.parametrize('payload', [
    {'power': {'off_seconds': 0}}, {'watchdog': {'down_minutes': 0}}, {'watchdog': {'recover_minutes': -1}},
    {'watchdog': {'max_cycles_6h': True}}, {'power': {'enabled': 'false'}}, {'power': {'entity': '../unsafe'}},
    {'watchdog': {'probe': {'host': 'host.example', 'port': 0}}}, {'watchdog': {'probe': {'host': '', 'port': 22}}},
    {'home_assistant': {'url': 'file:///etc/passwd'}}, {'home_assistant': {'url': 'https://name:password@ha.example'}},
    {'home_assistant': {'notify': 'phone/../../switch/turn_off'}},
])
async def test_invalid_values_are_rejected(app, payload):
    async with Client(app) as client:
        result = await client.put('/api/settings/recovery', json=payload)
        assert result.status_code == 422, result.text


async def test_tokens_are_not_reflected_in_validation_errors_or_accepted_in_host_profiles(app):
    secret = 'private-value-that-must-not-be-returned'
    host = await Add_Host(app, {})
    async with Client(app) as client:
        for payload in [[{'home_assistant': {'token': secret}}], {'home_assistant': {'token': [secret]}}, {'home_assistant': {'token': secret+'\n'}}, {'home_assistant': {'token': secret+'💥'}}]:
            result = await client.put('/api/settings/recovery', json=payload)
            assert result.status_code == 422 and secret not in result.text
        result = await client.patch(f"/api/hosts/{host['id']}/profile", json={'power': {'token': secret}})
        assert result.status_code == 422 and secret not in result.text
        assert not recovery_settings.Get_ManagedTokenPath().exists()


async def test_legacy_connection_is_adopted_but_multiple_connections_are_not_guessed(app, monkeypatch):
    monkeypatch.setenv('LEGACY_HA_TOKEN', 'legacy-actual-value')
    one = await Add_Host(app, {'power': {'url': 'http://legacy.example', 'token_secret': 'LEGACY_HA_TOKEN', 'notify': 'phone'}})
    async with Client(app) as client:
        data = (await client.get('/api/settings/recovery')).json()
        assert data['legacy_connection'] and data['home_assistant']['url'] == 'http://legacy.example'
        assert data['home_assistant']['token_present'] and 'legacy-actual-value' not in json.dumps(data)
        await client.put('/api/settings/recovery', json={'watchdog': {'down_minutes': 7}})
        assert (await client.get('/api/settings/recovery')).json()['home_assistant']['token_present']
        async with app.state.pool.connection() as conn:
            await conn.execute("DELETE FROM app_settings WHERE key='recovery'")
            await conn.commit()
        await Add_Host(app, {'power': {'url': 'http://other.example', 'token_secret': 'OTHER_TOKEN'}})
        data = (await client.get('/api/settings/recovery')).json()
        assert data['home_assistant']['url'] == '' and data['connection_warning']
        async with app.state.pool.connection() as conn:
            settings = await recovery_settings.Get_RecoverySettings(conn)
        assert recovery_settings.Get_EffectiveRecovery(settings, one['profile'])['power']['url'] == 'http://legacy.example'


async def test_options_use_get_only_and_hide_upstream_credentials_on_failure(app):
    calls = []
    def ha(request):
        calls.append((request.method, request.url.path))
        assert request.headers['authorization'] == 'Bearer private-token'
        if request.url.path == '/api/states':
            return httpx.Response(200, json=[{'entity_id': 'switch.host', 'attributes': {'friendly_name': 'Server power'}}, {'entity_id': 'sensor.other'}])
        return httpx.Response(200, json=[{'domain': 'notify', 'services': {'phone': {'name': 'My phone'}}}])
    app.state.ha_transport = httpx.MockTransport(ha)
    async with Client(app) as client:
        assert (await client.get('/api/settings/recovery/options')).status_code == 422
        assert (await client.put('/api/settings/recovery', json={'home_assistant': {'url': 'http://ha.example', 'token': 'private-token'}})).status_code == 200
        assert calls == []
        result = await client.get('/api/settings/recovery/options')
        assert result.status_code == 200 and result.json() == {'switches': [{'entity_id': 'switch.host', 'name': 'Server power'}], 'notifications': [{'service': 'phone', 'name': 'My phone'}]}
        assert calls == [('GET', '/api/states'), ('GET', '/api/services')]
        app.state.ha_transport = httpx.MockTransport(lambda request: httpx.Response(401))
        result = await client.get('/api/settings/recovery/options')
        assert result.status_code == 502 and 'private-token' not in result.text


async def test_runtime_uses_global_connection_and_host_entity_and_preserves_dry_run(app):
    calls = []
    def ha(request):
        calls.append((str(request.url), json.loads(request.content or b'{}'), request.headers.get('authorization')))
        return httpx.Response(200, json=[])
    app.state.ha_transport = httpx.MockTransport(ha)
    host = await Add_Host(app, {'power': {'entity': 'switch.host'}, 'watchdog': {'allow_agent_only': True}})
    async with Client(app) as client:
        assert (await client.put('/api/settings/recovery', json={'home_assistant': {'url': 'http://ha.example', 'token': 'private-token'}, 'power': {'enabled': True, 'dry_run': True, 'off_seconds': 0.001}})).status_code == 200
        await watchdog.Check_Hosts(app)
        assert calls == []
        await client.patch(f"/api/hosts/{host['id']}/profile", json={'power': {'entity': 'switch.host', 'dry_run': False}})
        async with app.state.pool.connection() as conn:
            await conn.execute("DELETE FROM events WHERE host_id=%s AND type='host.power_cycle_dry_run'", (host['id'],))
            await conn.commit()
        await watchdog.Check_Hosts(app)
        assert [c[0] for c in calls] == ['http://ha.example/api/services/switch/turn_off', 'http://ha.example/api/services/switch/turn_on']
        assert all(c[1] == {'entity_id': 'switch.host'} and c[2] == 'Bearer private-token' for c in calls)


async def test_only_admins_can_edit_or_query_home_assistant_but_viewers_can_read_defaults(app, monkeypatch):
    tokens = {}
    async with app.state.pool.connection() as conn:
        for role in ['viewer', 'operator', 'admin']:
            name = 'recovery-'+role+uuid.uuid4().hex[:6]
            user = await (await conn.execute("INSERT INTO users(username,role,password_hash) VALUES (%s,%s,'unused') RETURNING id", (name, role))).fetchone()
            tokens[role] = 'rmu_'+uuid.uuid4().hex
            await conn.execute("INSERT INTO api_tokens(user_id,name,token_hash) VALUES (%s,'recovery-test',%s)", (user['id'], Get_TokenHash(tokens[role])))
        await conn.commit()
    monkeypatch.setenv('RIGMETRIC_AUTH', 'on')
    async with Client(app) as client:
        assert (await client.get('/api/settings/recovery')).status_code == 401
        for role in ['viewer', 'operator', 'admin']:
            headers = {'Authorization': 'Bearer '+tokens[role]}
            assert (await client.get('/api/settings/recovery', headers=headers)).status_code == 200
            result = await client.put('/api/settings/recovery', headers=headers, json={'watchdog': {'down_minutes': 8}})
            assert result.status_code == (200 if role == 'admin' else 403)
            result = await client.get('/api/settings/recovery/options', headers=headers)
            assert result.status_code == (422 if role == 'admin' else 403)


def test_legacy_secret_names_cannot_escape_the_folder(monkeypatch, tmp_path):
    monkeypatch.setenv('RIGMETRIC_SECRETS_DIR', str(tmp_path/'secrets'))
    (tmp_path/'secrets').mkdir()
    (tmp_path/'outside').write_text('private')
    assert recovery_settings.Get_Secret('../outside') is None
    (tmp_path/'secrets'/'LINK').symlink_to(tmp_path/'outside')
    assert recovery_settings.Get_Secret('LINK') is None


def test_legacy_probe_strings_are_normalised_and_bad_probes_never_enable_power():
    settings = {'power': recovery_settings.DEFAULT_POWER, 'watchdog': recovery_settings.DEFAULT_WATCHDOG,
                'home_assistant': {}, 'legacy_connection': True}
    profile = {'power': {'enabled': True}, 'watchdog': {'probe': 'host.example:22'}}
    assert recovery_settings.Get_EffectiveRecovery(settings, profile)['watchdog']['probe'] == {'host': 'host.example', 'port': 22}
    profile['watchdog']['probe'] = 'bad host:bogus'
    assert recovery_settings.Get_EffectiveRecovery(settings, profile)['power']['enabled'] is False


async def test_database_failure_restores_the_previous_token_and_settings(app, monkeypatch):
    async with Client(app) as client:
        assert (await client.put('/api/settings/recovery', json={'home_assistant': {'url': 'http://original.example', 'token': 'original-token'}})).status_code == 200
    async def Fail_Commit(*args, **kwargs):
        raise RuntimeError('simulated database commit failure')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url='http://test') as client:
        for change in [{'token': 'replacement-token'}, {'clear_token': True}]:
            with monkeypatch.context() as patch:
                patch.setattr(psycopg.AsyncConnection, 'commit', Fail_Commit)
                result = await client.put('/api/settings/recovery', json={'home_assistant': {'url': 'http://changed.example', **change}})
            assert result.status_code == 500
            path = recovery_settings.Get_ManagedTokenPath()
            assert path.read_bytes() == b'original-token' and stat.S_IMODE(path.stat().st_mode) == 0o600
    async with Client(app) as client:
        assert (await client.get('/api/settings/recovery')).json()['home_assistant']['url'] == 'http://original.example'


async def test_legacy_implicit_live_mode_is_preserved_as_an_explicit_override_on_first_global_save(app, monkeypatch):
    monkeypatch.setenv('LEGACY_HA_TOKEN', 'legacy-token')
    host = await Add_Host(app, {'power': {'enabled': True, 'url': 'http://ha.example', 'token_secret': 'LEGACY_HA_TOKEN'}})
    async with Client(app) as client:
        rows = (await client.get('/api/hosts')).json()
        current = next(h for h in rows if h['id'] == str(host['id']))
        assert current['effective_recovery']['power']['dry_run'] is False
        result = await client.put('/api/settings/recovery', json={'watchdog': {'down_minutes': 9}})
        assert result.status_code == 200
        rows = (await client.get('/api/hosts')).json()
        current = next(h for h in rows if h['id'] == str(host['id']))
        assert current['profile']['power']['dry_run'] is False and current['effective_recovery']['power']['dry_run'] is False
        await client.patch(f"/api/hosts/{host['id']}/profile", json={'power': {'enabled': True}})
        rows = (await client.get('/api/hosts')).json()
        assert next(h for h in rows if h['id'] == str(host['id']))['effective_recovery']['power']['dry_run'] is True


async def test_ambiguous_legacy_connection_requires_an_explicit_global_address(app):
    await Add_Host(app, {'power': {'url': 'http://one.example', 'token_secret': 'ONE'}})
    await Add_Host(app, {'power': {'url': 'http://two.example', 'token_secret': 'TWO'}})
    async with Client(app) as client:
        result = await client.put('/api/settings/recovery', json={'watchdog': {'down_minutes': 9}})
        assert result.status_code == 422
        assert (await client.get('/api/settings/recovery')).json()['legacy_connection'] is True


def test_managed_token_read_errors_are_controlled(monkeypatch, tmp_path):
    monkeypatch.setenv('RIGMETRIC_MANAGED_SECRETS_DIR', str(tmp_path))
    (tmp_path/'home_assistant_token').mkdir()
    with pytest.raises(Exception) as error:
        recovery_settings.Get_ManagedToken()
    assert error.value.status_code == 503


async def test_settings_updates_wait_for_a_runtime_connection_and_token_snapshot(app):
    async with Client(app) as client:
        await client.put('/api/settings/recovery', json={'home_assistant': {'url': 'http://old.example', 'token': 'old-token'}})
        async with app.state.pool.connection() as conn:
            settings = await recovery_settings.Get_RecoverySettings(conn)
            pending = asyncio.create_task(client.put('/api/settings/recovery', json={'home_assistant': {'url': 'http://new.example', 'token': 'new-token'}}))
            await asyncio.sleep(0.05)
            assert not pending.done()
            assert settings['home_assistant']['url'] == 'http://old.example' and recovery_settings.Get_ManagedToken() == 'old-token'
        result = await pending
        assert result.status_code == 200 and recovery_settings.Get_ManagedToken() == 'new-token'


async def test_new_host_overrides_can_inherit_dry_run_before_the_first_global_save(app):
    host = await Add_Host(app, {'power': {'enabled': True, 'url': 'http://legacy.example'}})
    async with Client(app) as client:
        result = await client.patch(f"/api/hosts/{host['id']}/profile", json={'power': {'enabled': True}})
        assert result.status_code == 200 and result.json()['recovery_overrides'] is True
        rows = (await client.get('/api/hosts')).json()
        effective = next(h for h in rows if h['id'] == str(host['id']))['effective_recovery']
        assert effective['power']['dry_run'] is True
        assert (await client.put('/api/settings/recovery', json={'power': {'dry_run': True}})).status_code == 200
        rows = (await client.get('/api/hosts')).json()
        current = next(h for h in rows if h['id'] == str(host['id']))
        assert 'dry_run' not in current['profile']['power'] and current['effective_recovery']['power']['dry_run'] is True
        await client.put('/api/settings/recovery', json={'power': {'dry_run': False}})
        rows = (await client.get('/api/hosts')).json()
        assert next(h for h in rows if h['id'] == str(host['id']))['effective_recovery']['power']['dry_run'] is False


async def test_malformed_legacy_token_is_never_sent_or_written_to_failure_events(app, monkeypatch):
    token = 'private-legacy-token\ninvalid'
    monkeypatch.setenv('BAD_LEGACY_TOKEN', token)
    host = await Add_Host(app, {'power': {'enabled': True, 'url': 'http://ha.example', 'token_secret': 'BAD_LEGACY_TOKEN', 'entity': 'switch.host'}, 'watchdog': {'allow_agent_only': True}})
    calls = []
    app.state.ha_transport = httpx.MockTransport(lambda request: calls.append(request) or httpx.Response(200, json=[]))
    await watchdog.Check_Hosts(app)
    assert calls == []
    async with app.state.pool.connection() as conn:
        events = await (await conn.execute('SELECT payload FROM events WHERE host_id=%s', (host['id'],))).fetchall()
    assert token not in json.dumps(events)
