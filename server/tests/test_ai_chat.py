import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app import main
from tests.helpers import Run_App


@pytest.mark.asyncio
async def test_ai_chat_not_configured(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    app = main.Create_App()
    async with Run_App(app):
        async with app.state.pool.connection() as conn:   # start from "never configured", whatever ran before in this database
            await conn.execute('DELETE FROM app_settings')
            await conn.commit()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
            response = await client.post('/api/ai/chat', json={'messages': [{'role': 'user', 'content': 'test'}]})
            assert response.status_code == 409
            assert 'AI assistant is not set up' in response.json()['detail']


@pytest.mark.asyncio
async def test_ai_chat_configured_admin(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    app = main.Create_App()
    async with Run_App(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
            settings_payload = {
                'enabled': True,
                'base_url': 'http://example.com',
                'model': 'test-model',
                'api_key_secret': '',
                'system_note': '',
                'max_steps': 6
            }

            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 200

            from app.ai_chat import run_tool_loop, call_llm
            from app.ai_settings import Get_AiSettings

            step_count = [0]

            async def mock_call_llm(messages, settings, tool_definitions):
                step_count[0] += 1
                if step_count[0] == 1:
                    return {
                        'choices': [{
                            'message': {
                                'role': 'assistant',
                                'content': None,
                                'tool_calls': [{
                                    'id': 'call_1',
                                    'type': 'function',
                                    'function': {
                                        'name': 'list_runs',
                                        'arguments': '{}'
                                    }
                                }]
                            }
                        }]
                    }
                else:
                    return {
                        'choices': [{
                            'message': {
                                'role': 'assistant',
                                'content': 'Here is the final answer based on the benchmark data.',
                                'tool_calls': None
                            }
                        }]
                    }

            with patch('app.ai_chat.call_llm', side_effect=mock_call_llm):
                async with app.state.pool.connection() as conn:
                    settings = await Get_AiSettings(conn)
                    result = await run_tool_loop('test', settings, conn=conn)
                    assert 'reply' in result
                    assert 'steps' in result
                    assert 'Here is the final answer' in result['reply']
                    assert len(result['steps']) >= 1
                    assert result['steps'][0]['tool'] == 'list_runs'


@pytest.mark.asyncio
async def test_ai_chat_unknown_tool_refused(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    app = main.Create_App()
    async with Run_App(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
            settings_payload = {
                'enabled': True,
                'base_url': 'http://example.com',
                'model': 'test-model',
                'api_key_secret': '',
                'system_note': '',
                'max_steps': 6
            }

            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 200

            from app.ai_chat import run_tool_loop, call_llm
            from app.ai_settings import Get_AiSettings

            async def mock_call_llm(messages, settings, tool_definitions):
                return {
                    'choices': [{
                        'message': {
                            'role': 'assistant',
                            'content': None,
                            'tool_calls': [{
                                'id': 'call_1',
                                'type': 'function',
                                'function': {
                                    'name': 'unknown_tool',
                                    'arguments': '{}'
                                }
                            }]
                        }
                    }]
                }

            with patch('app.ai_chat.call_llm', side_effect=mock_call_llm):
                async with app.state.pool.connection() as conn:
                    settings = await Get_AiSettings(conn)

                    with pytest.raises(Exception) as exc_info:
                        await run_tool_loop('test', settings, conn=conn)
                    assert 'Unknown tool' in str(exc_info.value)


@pytest.mark.asyncio
async def test_ai_chat_unknown_tool_refused(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    app = main.Create_App()
    async with Run_App(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
            settings_payload = {
                'enabled': True,
                'base_url': 'http://example.com',
                'model': 'test-model',
                'api_key_secret': '',
                'system_note': '',
                'max_steps': 6
            }

            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 200

            from app.ai_chat import run_tool_loop, call_llm
            from app.ai_settings import Get_AiSettings

            async def mock_call_llm(messages, settings, tool_definitions):
                return {
                    'choices': [{
                        'message': {
                            'role': 'assistant',
                            'content': None,
                            'tool_calls': [{
                                'id': 'call_1',
                                'type': 'function',
                            'function': {
                                'name': 'nonexistent_tool',
                                'arguments': '{}'
                            }
                            }]
                        }
                    }]
                }

            with patch('app.ai_chat.call_llm', side_effect=mock_call_llm):
                async with app.state.pool.connection() as conn:
                    settings = await Get_AiSettings(conn)

                    with pytest.raises(Exception) as exc_info:
                        await run_tool_loop('test', settings, conn=conn)
                    assert 'Unknown tool' in str(exc_info.value)


@pytest.mark.asyncio
async def test_ai_chat_secret_not_in_get_settings(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    app = main.Create_App()
    async with Run_App(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
            settings_payload = {
                'enabled': True,
                'base_url': 'http://example.com',
                'model': 'test-model',
                'api_key_secret': 'SECRET_KEY_123',
                'system_note': '',
                'max_steps': 6
            }

            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 200

            response = await client.get('/api/settings/ai')
            assert response.status_code == 200
            data = response.json()
            assert 'settings' in data
            assert 'api_key_secret' not in data['settings']
            assert 'key_present' in data
            assert data['key_present'] is True


@pytest.mark.asyncio
async def test_ai_chat_viewer_can_chat_but_not_set_settings(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'on')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    app = main.Create_App()
    async with Run_App(app):
        from app.auth import Make_Token, Get_TokenHash
        viewer_token = Make_Token('rmu_')
        admin_token = Make_Token('rmu_')

        async with app.state.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO users (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s)",
                ('viewer_user', 'Viewer User', 'viewer', '$scrypt$32768$8$1$' + '00' * 16 + '$' + '00' * 32)
            )
            await conn.execute(
                "INSERT INTO users (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s)",
                ('admin_user', 'Admin User', 'admin', '$scrypt$32768$8$1$' + '00' * 16 + '$' + '00' * 32)
            )
            await conn.execute(
                "INSERT INTO api_tokens (user_id, name, token_hash, created_at) VALUES ((SELECT id FROM users WHERE username = %s), %s, %s, now())",
                ('viewer_user', 'test-token', Get_TokenHash(viewer_token))
            )
            await conn.execute(
                "INSERT INTO api_tokens (user_id, name, token_hash, created_at) VALUES ((SELECT id FROM users WHERE username = %s), %s, %s, now())",
                ('admin_user', 'test-token', Get_TokenHash(admin_token))
            )
            await conn.commit()

        settings_payload = {
            'enabled': True,
            'base_url': 'http://example.com',
            'model': 'test-model',
            'api_key_secret': '',
            'system_note': '',
            'max_steps': 6
        }

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 401

            response = await client.put('/api/settings/ai', json=settings_payload, headers={'Authorization': f'Bearer {admin_token}'})
            assert response.status_code == 200

            response = await client.put('/api/settings/ai', json=settings_payload, headers={'Authorization': f'Bearer {viewer_token}'})
            assert response.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize('role,settings,expected', [
    (None, {}, None),
    ('admin', {}, ['read_only']),
    ('admin', {'max_mode': 'invalid'}, ['read_only']),
    ('admin', {'max_mode': 'plan'}, ['read_only', 'plan']),
    ('viewer', {'max_mode': 'auto'}, ['read_only', 'plan']),
    ('operator', {'max_mode': 'manual'}, ['read_only', 'plan', 'manual']),
    ('operator', {'max_mode': 'bypass'}, ['read_only', 'plan', 'manual', 'accept_edits', 'auto']),
    ('admin', {'max_mode': 'bypass', 'api_key_secret': 'private'},
     ['read_only', 'plan', 'manual', 'accept_edits', 'auto', 'bypass']),
])
async def test_ai_modes_respect_authentication_role_and_configuration(role, settings, expected, monkeypatch):
    from fastapi import FastAPI
    from unittest.mock import MagicMock
    from app import ai_chat
    from app.auth import Principal
    app = FastAPI()
    app.include_router(ai_chat.router)
    app.state.pool = MagicMock()
    principal = Principal('caller', role, None, 'token') if role else None
    monkeypatch.setattr('app.auth.Find_Principal', AsyncMock(return_value=principal))
    monkeypatch.setattr(ai_chat, 'Get_AiSettings', AsyncMock(return_value=settings))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
        response = await client.get('/api/ai/modes')
    assert response.status_code == (401 if role is None else 200)
    if expected is not None:
        assert response.json() == expected


@pytest.mark.asyncio
@pytest.mark.parametrize('online', [False, True])
async def test_ai_host_tool_uses_the_supplied_application_state(online):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from app.ai_chat import list_hosts
    pool = MagicMock()
    conn = pool.connection.return_value.__aenter__.return_value
    cursor = SimpleNamespace(fetchall=AsyncMock(return_value=[{'id': 'host-1', 'name': 'test host'}]))
    conn.execute = AsyncMock(return_value=cursor)
    agents = MagicMock()
    agents.Is_Online.return_value = online
    rows = await list_hosts(app_state=SimpleNamespace(pool=pool, agents=agents))
    assert rows[0]['online'] is online
    agents.Is_Online.assert_called_once_with('host-1')
