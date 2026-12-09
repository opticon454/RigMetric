import pytest
from fastapi import HTTPException
from app.Send_Discord import Test_Settings, Set_NotificationChoice


@pytest.mark.parametrize('body', [
    {'enabled': 'yes'}, {'events': {'unknown': True}}, {'events': {'done': 1}},
    {'webhook': 'http://localhost/private'}, {'webhook': 'https://discord.com.evil/api/webhooks/1/token'},
    {'webhook': 123}, {'user_id': '@everyone'}, {'user_id': 123},
])
def test_invalid_settings(body):
    with pytest.raises(HTTPException):
        Test_Settings(body)


def test_valid_settings():
    Test_Settings({'enabled': True, 'events': {'done': True, 'failed': False},
                   'webhook': 'https://discord.com/api/webhooks/123/token', 'user_id': '123456789012345678'})
    Test_Settings({})


@pytest.mark.asyncio
async def test_run_choice():
    from unittest.mock import AsyncMock
    conn = AsyncMock()
    for value in (None, True, False):
        await Set_NotificationChoice(conn, 'jobs', 'id', {'discord_notifications': value})
        assert conn.execute.call_args.args[1] == (value, 'id')
    with pytest.raises(HTTPException):
        await Set_NotificationChoice(conn, 'jobs', 'id', {'discord_notifications': 'yes'})


def test_delivery_is_opt_in_and_isolated():
    from app.Send_Discord import Get_Destination
    global_settings = {'enabled': True, 'events': {'done': True}, 'webhook': 'global'}
    personal = {'enabled': True, 'webhook': 'personal'}
    job = {'discord_notifications': None, 'schedule_notifications': None}
    assert Get_Destination(global_settings, {}, job, 'done', True) is None
    assert Get_Destination(global_settings, personal, job, 'done', True) is personal
    assert Get_Destination(global_settings, personal, job, 'failed', True) is None
    assert Get_Destination({}, personal, job, 'done', True) is None
    assert Get_Destination(global_settings, {}, job, 'done', False) is global_settings
    job['schedule_notifications'] = False
    assert Get_Destination(global_settings, personal, job, 'done', True) is None
    job['discord_notifications'] = True
    assert Get_Destination(global_settings, personal, job, 'done', True) is personal
    personal['events'] = {'done': False}
    assert Get_Destination(global_settings, personal, job, 'done', True) is None
