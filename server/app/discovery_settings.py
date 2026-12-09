"""Whether agents guess at listening local ports for engines: one app-wide default, overridable per host (profile key probe_listeners)."""
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from psycopg.types.json import Jsonb
from .auth import Require_Auth, Require_Role

router = APIRouter(prefix='/api/settings/discovery', dependencies=[Depends(Require_Auth)])


async def Get_ProbeListeners(conn, profile=None):
    row = await (await conn.execute("SELECT value FROM app_settings WHERE key = 'discovery'")).fetchone()
    default = (row['value'] if row else {}).get('probe_listeners', True)
    override = (profile or {}).get('probe_listeners')
    return override if isinstance(override, bool) else default


async def Push_Discovery(app, conn, host_id, profile=None):
    if profile is None:
        row = await (await conn.execute('SELECT profile FROM hosts WHERE id = %s', (host_id,))).fetchone()
        profile = row['profile'] if row else {}
    await app.state.agents.Send(host_id, {'type': 'discovery.settings', 'probe_listeners': await Get_ProbeListeners(conn, profile)})


@router.get('')
async def Get_Discovery(request: Request):
    async with request.app.state.pool.connection() as conn:
        return {'probe_listeners': await Get_ProbeListeners(conn)}


@router.put('', dependencies=[Depends(Require_Role('admin'))])
async def Update_Discovery(request: Request, body: dict = Body(...)):
    if not isinstance(body.get('probe_listeners'), bool):
        raise HTTPException(422, 'probe_listeners must be true or false')
    async with request.app.state.pool.connection() as conn:
        await conn.execute("""INSERT INTO app_settings (key, value) VALUES ('discovery', %s)
                              ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""", (Jsonb({'probe_listeners': body['probe_listeners']}),))
        await conn.commit()
        for row in await (await conn.execute("SELECT id, profile FROM hosts")).fetchall():
            await Push_Discovery(request.app, conn, row['id'], row['profile'] or {})
    return {'probe_listeners': body['probe_listeners']}
