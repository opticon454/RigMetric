"""GET /api/settings/ai stays redacted while PUT keeps, replaces or removes the saved API key secret reference deliberately."""
import json
import uuid

import httpx
import pytest
import pytest_asyncio

from app import main
from app.auth import Get_TokenHash, Make_Token
from tests.helpers import Run_App


@pytest_asyncio.fixture
async def app(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '600')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    application = main.Create_App()
    async with Run_App(application):
        async def Clean():
            async with application.state.pool.connection() as conn:
                await conn.execute("DELETE FROM app_settings WHERE key = 'ai'")
                await conn.execute("DELETE FROM audit_log WHERE action = 'ai_settings.updated'")
                await conn.commit()
        await Clean()
        yield application
        await Clean()


def Client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test')


async def Read_Saved(app):
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute("SELECT value FROM app_settings WHERE key = 'ai'")).fetchone()
    return row['value'] if row else None


def Payload(**extra):
    body = {'enabled': True, 'base_url': 'http://ai.example.test/v1', 'model': 'test-model', 'system_note': '', 'max_steps': 6, 'max_mode': 'read_only'}
    body.update(extra)
    return body


async def test_put_response_and_get_are_redacted_and_report_key_present(app):
    async with Client(app) as client:
        result = await client.put('/api/settings/ai', json=Payload(api_key_secret='SAVED_KEY_REF'))
        assert result.status_code == 200, result.text
        assert 'SAVED_KEY_REF' not in result.text
        assert result.json()['key_present'] is True
        assert 'api_key_secret' not in result.json()['settings']
        result = await client.get('/api/settings/ai')
        assert result.status_code == 200
        body = result.json()
        assert 'SAVED_KEY_REF' not in result.text
        assert 'api_key_secret' not in body['settings']
        assert body['key_present'] is True
        assert body['settings']['base_url'] == 'http://ai.example.test/v1'
        assert (await Read_Saved(app))['api_key_secret'] == 'SAVED_KEY_REF'


async def test_saving_unrelated_settings_preserves_an_omitted_api_key_secret(app):
    async with Client(app) as client:
        assert (await client.put('/api/settings/ai', json=Payload(api_key_secret='SAVED_KEY_REF'))).status_code == 200
        result = await client.put('/api/settings/ai', json=Payload(base_url='http://moved.example.test/v1', model='other-model'))
        assert result.status_code == 200 and result.json()['key_present'] is True
        saved = await Read_Saved(app)
        assert saved['api_key_secret'] == 'SAVED_KEY_REF'
        assert saved['base_url'] == 'http://moved.example.test/v1'
        assert saved['model'] == 'other-model'


async def test_blank_api_key_secret_left_also_keeps_the_saved_reference(app):
    async with Client(app) as client:
        assert (await client.put('/api/settings/ai', json=Payload(api_key_secret='SAVED_KEY_REF'))).status_code == 200
        assert (await client.put('/api/settings/ai', json=Payload(api_key_secret=''))).status_code == 200
        assert (await Read_Saved(app))['api_key_secret'] == 'SAVED_KEY_REF'


async def test_explicit_replacement_swaps_the_saved_reference(app):
    async with Client(app) as client:
        assert (await client.put('/api/settings/ai', json=Payload(api_key_secret='OLD_KEY_REF'))).status_code == 200
        result = await client.put('/api/settings/ai', json=Payload(api_key_secret='NEW_KEY_REF'))
        assert result.status_code == 200 and 'OLD_KEY_REF' not in result.text and 'NEW_KEY_REF' not in result.text
        assert (await Read_Saved(app))['api_key_secret'] == 'NEW_KEY_REF'
        assert (await client.get('/api/settings/ai')).json()['key_present'] is True


async def test_explicit_removal_is_deliberate_and_leaves_no_reference(app):
    async with Client(app) as client:
        assert (await client.put('/api/settings/ai', json=Payload(api_key_secret='SAVED_KEY_REF'))).status_code == 200
        result = await client.put('/api/settings/ai', json=Payload(clear_api_key_secret=True))
        assert result.status_code == 200 and result.json()['key_present'] is False and 'SAVED_KEY_REF' not in result.text
        assert (await Read_Saved(app))['api_key_secret'] == ''
        result = await client.get('/api/settings/ai')
        assert result.json()['key_present'] is False and 'SAVED_KEY_REF' not in result.text


async def test_replacing_and_clearing_in_one_request_is_rejected(app):
    async with Client(app) as client:
        assert (await client.put('/api/settings/ai', json=Payload(api_key_secret='SAVED_KEY_REF'))).status_code == 200
        result = await client.put('/api/settings/ai', json=Payload(api_key_secret='NEW_KEY_REF', clear_api_key_secret=True))
        assert result.status_code == 422
        assert 'SAVED_KEY_REF' not in result.text and 'NEW_KEY_REF' not in result.text
        assert (await Read_Saved(app))['api_key_secret'] == 'SAVED_KEY_REF'


async def test_the_reference_is_stored_but_never_reaches_audit(app):
    async with Client(app) as client:
        assert (await client.put('/api/settings/ai', json=Payload(api_key_secret='SECRET_REF_NAME', system_note='note body'))).status_code == 200
    async with app.state.pool.connection() as conn:
        saved = await (await conn.execute("SELECT value FROM app_settings WHERE key = 'ai'")).fetchone()
        audit = await (await conn.execute("SELECT detail FROM audit_log WHERE action = 'ai_settings.updated'")).fetchall()
    assert 'SECRET_REF_NAME' in json.dumps(saved)   # the database stores the reference only, never the key value
    assert 'SECRET_REF_NAME' not in json.dumps([row['detail'] for row in audit])
    assert audit and audit[0]['detail']['api_key_secret_present'] is True


@pytest.mark.parametrize('payload', [
    Payload(base_url='ftp://ai.example.test'),
    Payload(base_url=123),
    Payload(model=['list']),
    Payload(api_key_secret=['SECRET_VALUE']),
    Payload(api_key_secret='x' * 101),
    Payload(clear_api_key_secret='yes'),
    Payload(system_note=5),
    Payload(max_steps=0),
    Payload(max_steps=11),
    Payload(max_steps='6'),
    Payload(enabled='true'),
    Payload(max_mode='everything'),
])
async def test_invalid_values_are_rejected_without_reflection(app, payload):
    async with Client(app) as client:
        result = await client.put('/api/settings/ai', json=payload)
        assert result.status_code == 422, result.text
        assert 'SECRET_VALUE' not in result.text


async def test_bypass_still_needs_its_confirmation(app):
    async with Client(app) as client:
        result = await client.put('/api/settings/ai', json=Payload(max_mode='bypass'))
        assert result.status_code == 400
        assert 'confirm_bypass' in result.json()['detail']
        assert (await client.put('/api/settings/ai', json=Payload(max_mode='bypass', confirm_bypass=True))).status_code == 200
        assert (await Read_Saved(app))['max_mode'] == 'bypass'


async def test_the_secret_name_is_a_reference_only_and_stays_out_of_errors_and_audit(app):
    secret = 'a-value-that-looks-like-a-key-but-must-not-leak-' + uuid.uuid4().hex
    async with Client(app) as client:
        result = await client.put('/api/settings/ai', json=Payload(api_key_secret=[secret]))
        assert result.status_code == 422 and secret not in result.text
        assert (await client.get('/api/settings/ai')).status_code == 200
    async with app.state.pool.connection() as conn:
        audit = await (await conn.execute("SELECT detail FROM audit_log WHERE action = 'ai_settings.updated'")).fetchall()
        assert secret not in json.dumps([row['detail'] for row in audit])


@pytest.mark.parametrize('role,method', [
    ('viewer', 'get'), ('operator', 'get'),
    ('viewer', 'put'), ('operator', 'put'), ('admin', 'put'),
])
async def test_roles_keep_the_existing_permissions(app, monkeypatch, role, method):
    token = Make_Token('rmu_')
    async with app.state.pool.connection() as conn:
        user = await (await conn.execute('INSERT INTO users (username, role, password_hash) VALUES (%s, %s, %s) RETURNING id',
                                         ('ai-settings-' + role + uuid.uuid4().hex[:6], role, 'unused'))).fetchone()
        await conn.execute("INSERT INTO api_tokens (user_id, name, token_hash) VALUES (%s, 'ai-settings-test', %s)", (user['id'], Get_TokenHash(token)))
        await conn.commit()
    monkeypatch.setenv('RIGMETRIC_AUTH', 'on')
    headers = {'Authorization': 'Bearer ' + token, 'X-RigMetric-Client': 'test'}
    async with Client(app) as client:
        call = client.get('/api/settings/ai', headers=headers) if method == 'get' else client.put('/api/settings/ai', json=Payload(), headers=headers)
        result = await call
        assert result.status_code == (200 if role == 'admin' else 403), result.text
        anonymous = await (client.get('/api/settings/ai') if method == 'get' else client.put('/api/settings/ai', json=Payload()))
        assert anonymous.status_code == 401
