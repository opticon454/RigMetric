"""Opt-in Discord webhooks, isolated by the run owner's account."""
import asyncio
import logging
import re
import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from psycopg.types.json import Jsonb
from .auth import Require_Role, Created_By_Id, Get_AuthMode

EVENTS = ['queued', 'started', 'done', 'failed', 'cancelled', 'missed', 'interrupted', 'skipped']
router = APIRouter(prefix='/api/settings/discord', dependencies=[Depends(Require_Role('operator'))])


def Test_Settings(body):
    if not isinstance(body.get('enabled', False), bool) or not isinstance(body.get('events', {}), dict):
        raise HTTPException(422, 'Invalid notification settings')
    if any(k not in EVENTS or not isinstance(v, bool) for k, v in body.get('events', {}).items()):
        raise HTTPException(422, 'Invalid notification event')
    if not isinstance(body.get('webhook', ''), str) or not isinstance(body.get('user_id', ''), str):
        raise HTTPException(422, 'Webhook and user ID must be strings')
    if body.get('webhook') and not re.fullmatch(r'https://discord\.com/api/webhooks/[0-9]+/[A-Za-z0-9_-]+', body['webhook']):
        raise HTTPException(422, 'Use a Discord channel webhook URL')
    if body.get('user_id') and not re.fullmatch(r'[0-9]{15,22}', body['user_id']):
        raise HTTPException(422, 'Invalid Discord user ID')


async def Get_Settings(conn, key):
    row = await (await conn.execute('SELECT value FROM app_settings WHERE key=%s', (key,))).fetchone()
    return row['value'] if row else {}


@router.get('')
async def Get_Discord(request: Request, global_config: bool = False):
    if global_config and not request.state.principal.Allows('admin'):
        raise HTTPException(403, 'Administrator required')
    key = 'discord' if global_config else 'discord:' + str(Created_By_Id(request.state.principal))
    async with request.app.state.pool.connection() as conn:
        data = dict(await Get_Settings(conn, key))
    data['webhook_present'] = bool(data.pop('webhook', ''))
    return data


@router.put('')
async def Set_Discord(request: Request, body: dict = Body(...), global_config: bool = False):
    if global_config and not request.state.principal.Allows('admin'):
        raise HTTPException(403, 'Administrator required')
    Test_Settings(body)
    key = 'discord' if global_config else 'discord:' + str(Created_By_Id(request.state.principal))
    async with request.app.state.pool.connection() as conn:
        old = await Get_Settings(conn, key)
        data = {k: body[k] for k in ('enabled', 'events', 'user_id') if k in body}
        data['webhook'] = body.get('webhook') or old.get('webhook', '')
        if body.get('clear_webhook') is True:
            data['webhook'] = ''
        await conn.execute('INSERT INTO app_settings(key,value) VALUES (%s,%s) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, Jsonb(data)))
        await conn.commit()
    return {'ok': True}


async def Set_NotificationChoice(conn, table, row_id, body):
    choice = body.get('discord_notifications')
    if choice is not None and not isinstance(choice, bool):
        raise HTTPException(422, 'discord_notifications must be a boolean or null')
    await conn.execute(f'UPDATE {table} SET discord_notifications=%s WHERE id=%s', (choice, row_id))


def Get_Destination(global_settings, personal, job, kind, multi):
    if not global_settings.get('enabled'):
        return None
    choice = job['discord_notifications'] if job['discord_notifications'] is not None else job['schedule_notifications']
    enabled = personal.get('enabled', False) if personal else global_settings.get('enabled', False)
    destination = personal if personal or multi else global_settings
    events = {**global_settings.get('events', {}), **personal.get('events', {})}
    if (choice if choice is not None else enabled) and events.get(kind, False) and destination.get('webhook'):
        return destination
    return None


async def Run_Discord(app):
    while True:
        try:
            async with app.state.pool.connection() as conn:
                # One worker owns delivery; the cursor also prevents replay after a restart.
                if await (await conn.execute('SELECT pg_try_advisory_xact_lock(727309) AS locked')).fetchone() == {'locked': True}:
                    await conn.execute("INSERT INTO app_settings(key,value) SELECT 'discord_cursor', to_jsonb(COALESCE(max(id),0)) FROM events ON CONFLICT DO NOTHING")
                    cursor = await Get_Settings(conn, 'discord_cursor')
                    rows = await (await conn.execute("SELECT * FROM events WHERE id>%s ORDER BY id LIMIT 100", (cursor,))).fetchall()
                    global_settings = await Get_Settings(conn, 'discord')
                    async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
                        for event in rows:
                            job_id = event['payload'].get('job_id')
                            if global_settings.get('enabled') and job_id and event['type'] in ('job.queued', 'job.started', 'job.finished', 'job.missed', 'job.interrupted'):
                                job = await (await conn.execute('SELECT j.*, s.discord_notifications AS schedule_notifications FROM jobs j LEFT JOIN schedules s ON s.id=j.schedule_id WHERE j.id=%s', (job_id,))).fetchone()
                                if job:
                                    personal = await Get_Settings(conn, 'discord:' + str(job['created_by_id']))
                                    kind = event['payload'].get('status', job['status']) if event['type'] == 'job.finished' else event['type'].split('.')[1]
                                    destination = Get_Destination(global_settings, personal, job, kind, Get_AuthMode() == 'multi')
                                    if destination:
                                        user = destination.get('user_id', '')
                                        try:
                                            response = await client.post(destination['webhook'], params={'wait': 'true'}, json={'content': f"{('<@' + user + '> ') if user else ''}RigMetric job {job_id}: {kind}", 'allowed_mentions': {'parse': [], 'users': [user] if user else []}})
                                            response.raise_for_status()
                                        # shortcut: failed delivery is logged once, add a retry queue if guaranteed delivery is needed.
                                        except httpx.HTTPError:
                                            logging.getLogger(__name__).warning('Discord delivery failed for event %s', event['id'])
                            await conn.execute("UPDATE app_settings SET value=%s WHERE key='discord_cursor'", (Jsonb(event['id']),))
                    await conn.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.getLogger(__name__).exception('Discord notification worker failed')
        await asyncio.sleep(3)
