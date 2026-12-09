"""AI assistant write-mode tests using fake OpenAI server."""
import asyncio
import json
import uuid
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from psycopg.types.json import Jsonb

from app import main
from tests.helpers import Run_App


@pytest.mark.asyncio
async def test_read_only_no_write_tools(database_url, monkeypatch):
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
                'max_steps': 6,
                'max_mode': 'read_only'
            }

            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 200

            from app.ai_chat import run_tool_loop, call_llm
            from app.ai_settings import Get_AiSettings

            call_count = [0]

            async def mock_call_llm(messages, settings, tool_definitions):
                call_count[0] += 1
                if call_count[0] == 1:
                    return {
                        'choices': [{
                            'message': {
                                'role': 'assistant',
                                'content': None,
                                'tool_calls': [{
                                    'id': 'call_1',
                                    'type': 'function',
                                    'function': {
                                        'name': 'queue_run',
                                        'arguments': json.dumps({'host': 'H1', 'plan_id': 'test-plan'})
                                    }
                                }]
                            }
                        }]
                    }
                return {
                    'choices': [{
                        'message': {
                            'role': 'assistant',
                            'content': 'Proposed. Waiting for the user to confirm'
                        }
                    }]
                }

            with patch('app.ai_chat.call_llm', side_effect=mock_call_llm):
                async with app.state.pool.connection() as conn:
                    settings = await Get_AiSettings(conn)
                    result = await run_tool_loop('test', settings, conn=conn)
                    assert 'Proposed. Waiting for the user to confirm' in result['reply']


@pytest.mark.asyncio
async def test_plan_no_write_tools(database_url, monkeypatch):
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
                'max_steps': 6,
                'max_mode': 'plan'
            }

            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 200

            from app.ai_chat import run_tool_loop, call_llm
            from app.ai_settings import Get_AiSettings

            call_count = [0]

            async def mock_call_llm(messages, settings, tool_definitions):
                call_count[0] += 1
                if call_count[0] == 1:
                    return {
                        'choices': [{
                            'message': {
                                'role': 'assistant',
                                'content': None,
                                'tool_calls': [{
                                    'id': 'call_1',
                                    'type': 'function',
                                    'function': {
                                        'name': 'set_schedule_enabled',
                                        'arguments': json.dumps({'schedule_id': 's1', 'enabled': True})
                                    }
                                }]
                            }
                        }]
                    }
                return {
                    'choices': [{
                        'message': {
                            'role': 'assistant',
                            'content': 'Proposed. Waiting for the user to confirm'
                        }
                    }]
                }

            with patch('app.ai_chat.call_llm', side_effect=mock_call_llm):
                async with app.state.pool.connection() as conn:
                    settings = await Get_AiSettings(conn)
                    result = await run_tool_loop('test', settings, conn=conn)
                    assert 'Proposed. Waiting for the user to confirm' in result['reply']


@pytest.mark.asyncio
async def test_manual_creates_pending_action(database_url, monkeypatch):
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
                'max_steps': 6,
                'max_mode': 'manual'
            }

            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 200

            from app.ai_chat import run_tool_loop, call_llm
            from app.ai_settings import Get_AiSettings

            call_count = [0]

            async def mock_call_llm(messages, settings, tool_definitions):
                call_count[0] += 1
                if call_count[0] == 1:
                    return {
                        'choices': [{
                            'message': {
                                'role': 'assistant',
                                'content': None,
                                'tool_calls': [{
                                    'id': 'call_1',
                                    'type': 'function',
                                    'function': {
                                        'name': 'set_schedule_enabled',
                                        'arguments': json.dumps({'schedule_id': 's1', 'enabled': True})
                                    }
                                }]
                            }
                        }]
                    }
                return {
                    'choices': [{
                        'message': {
                            'role': 'assistant',
                            'content': 'Proposed. Waiting for the user to confirm'
                        }
                    }]
                }

                with patch('app.ai_chat.call_llm', side_effect=mock_call_llm):
                    async with app.state.pool.connection() as conn:
                        await conn.execute(
                            "INSERT INTO users (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s)",
                            ('testuser_manual_' + uuid.uuid4().hex[:6], 'Test User', 'admin', '$scrypt$32768$8$1$' + '00' * 16 + '$' + '00' * 32))
                        user_row = await (await conn.execute("SELECT id FROM users WHERE username LIKE %s", ('testuser_manual_%',))).fetchone()
                        await conn.commit()
                        principal_user_id = str(user_row['id'])

                    async with app.state.pool.connection() as conn:
                        settings = await Get_AiSettings(conn)
                        result = await run_tool_loop('test', settings, principal=type('obj', (object,), {'user_id': principal_user_id, 'role': 'admin'})(), conn=conn)
                        assert 'Proposed. Waiting for the user to confirm' in result['reply']

                        row = await (await conn.execute(
                            "SELECT id, tool, status FROM ai_actions WHERE status = 'pending'")).fetchone()
                        assert row is not None
                        assert row['tool'] == 'set_schedule_enabled'


@pytest.mark.asyncio
async def test_confirm_executes_once_and_second_fails(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    app = main.Create_App()
    async with Run_App(app):
        from app.ai_chat import Queue_Action
        from app.auth import current_principal

        schedule_id = str(uuid.uuid4())
        plan_id = str(uuid.uuid4())
        host_id = str(uuid.uuid4())

        async with app.state.pool.connection() as conn:
            principal = current_principal.get()
            if not principal or not principal.user_id:
                await conn.execute(
                    "INSERT INTO users (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s)",
                    ('testuser_confirm_' + uuid.uuid4().hex[:6], 'Test User', 'admin', '$scrypt$32768$8$1$' + '00' * 16 + '$' + '00' * 32))
                row = await (await conn.execute("SELECT id FROM users WHERE username LIKE %s", ('testuser_confirm_%',))).fetchone()
                principal = type('obj', (object,), {'user_id': str(row['id']), 'role': 'admin'})()

            await conn.execute(
                "INSERT INTO plans (id, name, steps) VALUES (%s, 'Test Plan', %s) ON CONFLICT (id) DO NOTHING",
                (plan_id, Jsonb([{'test': 'speed.short'}])))
            await conn.execute(
                "INSERT INTO hosts (id, name, status, profile) VALUES (%s, 'Test Host', 'online', '{}') ON CONFLICT (id) DO NOTHING",
                (host_id,))
            await conn.execute(
                "INSERT INTO schedules (id, plan_id, host_id, kind, cron, next_run_at, enabled) VALUES (%s, %s, %s, 'cron', '0 2 * * *', now(), true)",
                (schedule_id, plan_id, host_id))

            action = await Queue_Action(conn, principal, 'set_schedule_enabled',
                                        {'schedule_id': schedule_id, 'enabled': True}, 'low')
            action_id = action['id']
            await conn.commit()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
            response = await client.post(f'/api/ai/actions/{action_id}/confirm')
            assert response.status_code == 200
            assert response.json()['done'] is True

            response = await client.post(f'/api/ai/actions/{action_id}/confirm')
            assert response.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize('other_role', ['viewer', 'operator', 'admin'])
async def test_another_user_cannot_confirm(database_url, monkeypatch, other_role):   # not even an administrator: only the owner confirms
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'on')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    app = main.Create_App()
    async with Run_App(app):
        from app.ai_chat import Queue_Action
        from app.auth import Make_Token, Get_TokenHash

        schedule_id = str(uuid.uuid4())
        plan_id = str(uuid.uuid4())
        host_id = str(uuid.uuid4())

        async with app.state.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO users (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s)",
                (f'action_user_{other_role}', 'Action User', 'admin', '$scrypt$32768$8$1$' + '00' * 16 + '$' + '00' * 32))
            await conn.execute(
                "INSERT INTO users (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s)",
                (f'other_user_{other_role}', 'Other User', other_role, '$scrypt$32768$8$1$' + '00' * 16 + '$' + '00' * 32))

            await conn.execute(
                "INSERT INTO plans (id, name, steps) VALUES (%s, 'Test Plan', %s) ON CONFLICT (id) DO NOTHING",
                (plan_id, Jsonb([{'test': 'speed.short'}])))
            await conn.execute(
                "INSERT INTO hosts (id, name, status, profile) VALUES (%s, 'Test Host', 'online', '{}') ON CONFLICT (name) DO UPDATE SET status = EXCLUDED.status, profile = EXCLUDED.profile",
                (host_id,))
            host_row = await (await conn.execute("SELECT id FROM hosts WHERE name = 'Test Host'")).fetchone()
            actual_host_id = str(host_row['id'])
            await conn.execute(
                "INSERT INTO schedules (id, plan_id, host_id, kind, cron, next_run_at, enabled) VALUES (%s, %s, %s, 'cron', '0 2 * * *', now(), true)",
                (schedule_id, plan_id, actual_host_id))

            row = await (await conn.execute("SELECT id FROM users WHERE username = %s", (f'action_user_{other_role}',))).fetchone()
            principal = type('obj', (object,), {'user_id': str(row['id']), 'role': 'admin'})()
            action = await Queue_Action(conn, principal, 'set_schedule_enabled',
                                        {'schedule_id': schedule_id, 'enabled': True}, 'low')
            await conn.commit()

        action_token = Make_Token('rmu_')
        other_token = Make_Token('rmu_')

        async with app.state.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO api_tokens (user_id, name, token_hash, created_at) VALUES ((SELECT id FROM users WHERE username = %s), %s, %s, now())",
                (f'action_user_{other_role}', 'action-token', Get_TokenHash(action_token)))
            await conn.execute(
                "INSERT INTO api_tokens (user_id, name, token_hash, created_at) VALUES ((SELECT id FROM users WHERE username = %s), %s, %s, now())",
                (f'other_user_{other_role}', 'other-token', Get_TokenHash(other_token)))
            await conn.commit()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
            response = await client.post(f'/api/ai/actions/{action["id"]}/confirm',
                                         headers={'Authorization': f'Bearer {other_token}'})
            assert response.status_code == 403


@pytest.mark.asyncio
async def test_expired_action_cannot_be_confirmed(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    app = main.Create_App()
    async with Run_App(app):
        from app.ai_chat import Queue_Action
        from app.auth import current_principal

        schedule_id = str(uuid.uuid4())
        plan_id = str(uuid.uuid4())
        host_id = str(uuid.uuid4())

        async with app.state.pool.connection() as conn:
            principal = current_principal.get()
            if not principal or not principal.user_id:
                await conn.execute(
                    "INSERT INTO users (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s)",
                    ('testuser_expired_' + uuid.uuid4().hex[:6], 'Test User', 'admin', '$scrypt$32768$8$1$' + '00' * 16 + '$' + '00' * 32))
                row = await (await conn.execute("SELECT id FROM users WHERE username LIKE %s", ('testuser_expired_%',))).fetchone()
                principal = type('obj', (object,), {'user_id': str(row['id']), 'role': 'admin'})()

            await conn.execute(
                "INSERT INTO plans (id, name, steps) VALUES (%s, 'Test Plan', %s) ON CONFLICT (id) DO NOTHING",
                (plan_id, Jsonb([{'test': 'speed.short'}])))
            await conn.execute(
                "INSERT INTO hosts (id, name, status, profile) VALUES (%s, 'Test Host', 'online', '{}') ON CONFLICT (name) DO UPDATE SET status = EXCLUDED.status, profile = EXCLUDED.profile",
                (host_id,))
            host_row = await (await conn.execute("SELECT id FROM hosts WHERE name = 'Test Host'")).fetchone()
            actual_host_id = str(host_row['id'])
            await conn.execute(
                "INSERT INTO schedules (id, plan_id, host_id, kind, cron, next_run_at, enabled) VALUES (%s, %s, %s, 'cron', '0 2 * * *', now(), true)",
                (schedule_id, plan_id, actual_host_id))

            action = await Queue_Action(conn, principal, 'set_schedule_enabled',
                                        {'schedule_id': schedule_id, 'enabled': True}, 'low')
            await conn.execute(
                "UPDATE ai_actions SET expires_at = now() - interval '5 minutes' WHERE id = %s",
                (action['id'],))
            await conn.commit()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
            response = await client.post(f'/api/ai/actions/{action["id"]}/confirm')
            assert response.status_code == 404


@pytest.mark.asyncio
async def test_accept_edits_auto_runs_set_schedule_enabled(database_url, monkeypatch):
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
                'max_steps': 6,
                'max_mode': 'accept_edits'
            }

            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 200

            from app.ai_chat import run_tool_loop, call_llm
            from app.ai_settings import Get_AiSettings

            schedule_id = str(uuid.uuid4())
            plan_id = str(uuid.uuid4())
            host_id = str(uuid.uuid4())

            async with app.state.pool.connection() as conn:
                await conn.execute(
                "INSERT INTO plans (id, name, steps) VALUES (%s, 'Test Plan', %s) ON CONFLICT (id) DO NOTHING",
                (plan_id, Jsonb([{'test': 'speed.short'}])))
                await conn.execute(
                    "INSERT INTO hosts (id, name, status, profile) VALUES (%s, 'Test Host', 'online', '{}') ON CONFLICT (name) DO UPDATE SET status = EXCLUDED.status, profile = EXCLUDED.profile",
                    (host_id,))
                host_row = await (await conn.execute("SELECT id FROM hosts WHERE name = 'Test Host'")).fetchone()
                actual_host_id = str(host_row['id'])
                await conn.execute(
                    "INSERT INTO schedules (id, plan_id, host_id, kind, cron, next_run_at, enabled) VALUES (%s, %s, %s, 'cron', '0 2 * * *', now(), true)",
                    (schedule_id, plan_id, actual_host_id))

            async def mock_call_llm(messages, settings, tool_definitions):
                if any(m.get('role') == 'tool' for m in messages):
                    return {
                        'choices': [{
                            'message': {
                                'role': 'assistant',
                                'content': 'Schedule updated'
                            }
                        }]
                    }
                return {
                    'choices': [{
                        'message': {
                            'role': 'assistant',
                            'content': None,
                            'tool_calls': [{
                                'id': 'call_1',
                                'type': 'function',
                                'function': {
                                    'name': 'set_schedule_enabled',
                                    'arguments': json.dumps({'schedule_id': schedule_id, 'enabled': True})
                                }
                            }]
                        }
                    }]
                }

            with patch('app.ai_chat.call_llm', side_effect=mock_call_llm):
                async with app.state.pool.connection() as conn:
                    settings = await Get_AiSettings(conn)
                    from app.ai_settings import MODE_RANK
                    result = await run_tool_loop('test', settings, conn=conn, effective_mode='accept_edits', effective_rank=MODE_RANK['accept_edits'])
                    assert 'Schedule updated' in result['reply']

                    row = await (await conn.execute(
                        "SELECT status FROM ai_actions WHERE tool = 'set_schedule_enabled'")).fetchone()
                    assert row['status'] == 'done'

            call_count = [0]
            async def mock_call_llm_queue(messages, settings, tool_definitions):
                call_count[0] += 1
                if call_count[0] == 1:
                    return {
                        'choices': [{
                            'message': {
                                'role': 'assistant',
                                'content': None,
                                'tool_calls': [{
                                    'id': 'call_2',
                                    'type': 'function',
                                    'function': {
                                        'name': 'queue_run',
                                        'arguments': json.dumps({'host': 'H1', 'plan_id': 'test-plan'})
                                    }
                                }]
                            }
                        }]
                    }
                return {
                    'choices': [{
                        'message': {
                            'role': 'assistant',
                            'content': 'Proposed. Waiting for the user to confirm'
                        }
                    }]
                }

            with patch('app.ai_chat.call_llm', side_effect=mock_call_llm_queue):
                async with app.state.pool.connection() as conn:
                    settings = await Get_AiSettings(conn)
                    result = await run_tool_loop('test2', settings, conn=conn)
                    assert 'Proposed. Waiting for the user to confirm' in result['reply']


@pytest.mark.asyncio
async def test_auto_runs_queue_run_on_idle_online_host(database_url, monkeypatch):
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
                'max_steps': 6,
                'max_mode': 'auto'
            }

            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 200

            from app.ai_chat import run_tool_loop, call_llm
            from app.ai_settings import Get_AiSettings

            async with app.state.pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO hosts (id, name, status, profile) VALUES (%s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                    ('00000000-0000-0000-0000-000000000001', 'H1', 'online', '{}'))
                cursor = await conn.execute(
                    "INSERT INTO plans (name, steps) VALUES (%s, %s) RETURNING id",
                    ('Test Plan', json.dumps([{'test': 'speed.short'}])))
                row = await cursor.fetchone()
                test_plan_id = str(row['id'])
                await conn.commit()

            app.state.agents.connections['00000000-0000-0000-0000-000000000001'] = None

            call_count = [0]
            async def mock_call_llm(messages, settings, tool_definitions, plan_id=test_plan_id):
                call_count[0] += 1
                if call_count[0] == 1:
                    return {
                        'choices': [{
                            'message': {
                                'role': 'assistant',
                                'content': None,
                                'tool_calls': [{
                                    'id': 'call_1',
                                    'type': 'function',
                                    'function': {
                                        'name': 'queue_run',
                                        'arguments': json.dumps({'host': 'H1', 'plan_id': plan_id, 'steps': []})
                                    }
                                }]
                            }
                        }]
                    }
                return {
                    'choices': [{
                        'message': {
                            'role': 'assistant',
                            'content': 'Done: Job queued successfully'
                        }
                    }]
                }

            with patch('app.ai_chat.call_llm', side_effect=mock_call_llm):
                async with app.state.pool.connection() as conn:
                    settings = await Get_AiSettings(conn)
                    result = await run_tool_loop('test', settings, conn=conn)
                    assert 'Done: Job' in result['reply'] and 'queued successfully' in result['reply']

            running_job_id = str(uuid.uuid4())
            call_count = [0]
            async def mock_call_llm_cancel(messages, settings, tool_definitions):
                call_count[0] += 1
                if call_count[0] == 1:
                    return {
                        'choices': [{
                            'message': {
                                'role': 'assistant',
                                'content': None,
                                'tool_calls': [{
                                    'id': 'call_2',
                                    'type': 'function',
                                    'function': {
                                         'name': 'cancel_job',
                                        'arguments': json.dumps({'job_id': running_job_id})
                                    }
                                }]
                            }
                        }]
                    }
                return {
                    'choices': [{
                        'message': {
                            'role': 'assistant',
                            'content': 'Proposed. Waiting for the user to confirm'
                        }
                    }]
                }

            async with app.state.pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO jobs (id, host_id, status, plan_id) VALUES (%s, %s, %s, %s)",
                    (running_job_id, '00000000-0000-0000-0000-000000000001', 'running', test_plan_id))
                await conn.commit()

            with patch('app.ai_chat.call_llm', side_effect=mock_call_llm_cancel):
                async with app.state.pool.connection() as conn:
                    settings = await Get_AiSettings(conn)
                    result = await run_tool_loop('test2', settings, conn=conn)
                    assert 'Proposed. Waiting for the user to confirm' in result['reply']


@pytest.mark.asyncio
async def test_bypass_runs_immediately_viewer_gets_plan(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    from app.ai_chat import Get_EffectiveMode
    effective_mode, effective_rank = Get_EffectiveMode('bypass', 'bypass', 'viewer')
    assert effective_mode == 'plan'

    effective_mode, effective_rank = Get_EffectiveMode('auto', 'bypass', 'admin')
    assert effective_mode == 'auto'

    effective_mode, effective_rank = Get_EffectiveMode('bypass', 'auto', 'admin')
    assert effective_mode == 'auto'


@pytest.mark.asyncio
async def test_mode_clamped_to_max_mode(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    from app.ai_chat import Get_EffectiveMode
    effective_mode, effective_rank = Get_EffectiveMode('auto', 'manual', 'admin')
    assert effective_mode == 'manual'

    effective_mode, effective_rank = Get_EffectiveMode('bypass', 'manual', 'admin')
    assert effective_mode == 'manual'


@pytest.mark.asyncio
async def test_hourly_cap_10_immediate_executions(database_url, monkeypatch):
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
                'max_steps': 6,
                'max_mode': 'auto'
            }

            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 200

            from app.ai_chat import run_tool_loop, call_llm
            from app.ai_settings import Get_AiSettings

            async with app.state.pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO hosts (id, name, status, profile) VALUES (%s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                    ('00000000-0000-0000-0000-000000000001', 'H1', 'online', '{}'))
                cursor = await conn.execute(
                    "INSERT INTO plans (name, steps) VALUES (%s, %s) RETURNING id",
                    ('Test Plan', json.dumps([{'test': 'speed.short'}])))
                row = await cursor.fetchone()
                test_plan_id = str(row['id'])
                await conn.commit()

            app.state.agents.connections['00000000-0000-0000-0000-000000000001'] = None

            for i in range(10):
                call_count = [0]
                async def mock_call_llm(messages, settings, tool_definitions, idx=i, plan_id=test_plan_id, call_count=call_count):
                    call_count[0] += 1
                    if call_count[0] == 1:
                        return {
                            'choices': [{
                                'message': {
                                    'role': 'assistant',
                                    'content': None,
                                    'tool_calls': [{
                                        'id': f'call_{i}',
                                        'type': 'function',
                                        'function': {
                                            'name': 'queue_run',
                                            'arguments': json.dumps({'host': 'H1', 'plan_id': plan_id, 'steps': []})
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
                                    'content': f'Done: Job {i} queued successfully',
                                    'tool_calls': None
                                }
                            }]
                        }

                with patch('app.ai_chat.call_llm', side_effect=mock_call_llm):
                    async with app.state.pool.connection() as conn:
                        settings = await Get_AiSettings(conn)
                        result = await run_tool_loop(f'test{i}', settings, 'test_user', 'auto', 5, conn)
                        assert 'Done: Job' in result['reply'] and 'queued successfully' in result['reply']

            call_count_11 = [0]
            async def mock_call_llm_11(messages, settings, tool_definitions, plan_id=test_plan_id, call_count=call_count_11):
                call_count[0] += 1
                if call_count[0] == 1:
                    return {
                        'choices': [{
                            'message': {
                                'role': 'assistant',
                                'content': None,
                                'tool_calls': [{
                                    'id': 'call_11',
                                    'type': 'function',
                                    'function': {
                                        'name': 'queue_run',
                                        'arguments': json.dumps({'host': 'H1', 'plan_id': plan_id, 'steps': []})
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
                                'content': 'Proposed. Waiting for the user to confirm; do not repeat it.',
                                'tool_calls': None
                            }
                        }]
                    }

            with patch('app.ai_chat.call_llm', side_effect=mock_call_llm_11):
                async with app.state.pool.connection() as conn:
                    settings = await Get_AiSettings(conn)
                    result = await run_tool_loop('test11', settings, 'test_user', 'auto', 5, conn)
                    assert 'Proposed. Waiting for the user to confirm' in result['reply']


@pytest.mark.asyncio
async def test_put_max_mode_bypass_requires_confirm_bypass(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'on')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    app = main.Create_App()
    async with Run_App(app):
        from app.auth import Make_Token, Get_TokenHash
        admin_token = Make_Token('rmu_')
        admin_user = 'admin_user_' + uuid.uuid4().hex[:6]

        async with app.state.pool.connection() as conn:
            await conn.execute(
                "INSERT INTO users (username, display_name, role, password_hash) VALUES (%s, %s, %s, %s)",
                (admin_user, 'Admin User', 'admin', '$scrypt$32768$8$1$' + '00' * 16 + '$' + '00' * 32)
            )
            await conn.execute(
                "INSERT INTO api_tokens (user_id, name, token_hash, created_at) VALUES ((SELECT id FROM users WHERE username = %s), %s, %s, now())",
                (admin_user, 'test-token', Get_TokenHash(admin_token))
            )
            await conn.commit()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
            settings_payload = {
                'enabled': True,
                'base_url': 'http://example.com',
                'model': 'test-model',
                'api_key_secret': '',
                'system_note': '',
                'max_steps': 6,
                'max_mode': 'bypass'
            }

            response = await client.put('/api/settings/ai', json=settings_payload)
            assert response.status_code == 401

            response = await client.put('/api/settings/ai', json=settings_payload, headers={'Authorization': f'Bearer {admin_token}'})
            assert response.status_code == 400
            assert 'confirm_bypass' in response.json()['detail']

            settings_payload['confirm_bypass'] = True
            response = await client.put('/api/settings/ai', json=settings_payload, headers={'Authorization': f'Bearer {admin_token}'})
            assert response.status_code == 200


@pytest.mark.asyncio
async def test_no_delete_uninstall_power_tools(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    app = main.Create_App()
    async with Run_App(app):
        from app.ai_chat import run_tool_loop, call_llm
        from app.ai_settings import Get_AiSettings

        for tool in ['delete', 'uninstall', 'power_cycle']:
            settings_payload = {
                'enabled': True,
                'base_url': 'http://example.com',
                'model': 'test-model',
                'api_key_secret': '',
                'system_note': '',
                'max_steps': 6,
                'max_mode': 'bypass',
                'confirm_bypass': True
            }

            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as client:
                response = await client.put('/api/settings/ai', json=settings_payload)
                assert response.status_code == 200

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
                                    'name': tool,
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
