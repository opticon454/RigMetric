"""Update an agent from the server's own downloads, only when its host is idle.

An administrator asks for the update; the host's profile records it as pending. While it is pending, new jobs on that host wait ("agent update pending").
Once the host is online with no running job, the server sends the agent the file name, its path and the SHA-256 from the downloads folder. The agent
checks the SHA-256, replaces itself and restarts. The next hello reports the SHA-256 of the running executable; when it matches, the request is done.
A failed update is recorded and no longer blocks the host's jobs.
"""
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb

from .auth import Get_ClientIp, Require_Auth, Require_Role, Write_Audit
from .downloads import _get_downloads_dir, _parse_sha256sums
from .events import Send_Event

router = APIRouter(prefix='/api', dependencies=[Depends(Require_Auth)])

RESEND_SECONDS = 300   # if the agent has not come back with the new build after this long, ask again


def Pick_File(os_name, arch):
    """The downloads file name for a host's platform, or None."""
    if not os_name or not arch:
        return None
    return f"rigmetric-agent-{os_name}-{arch}{'.exe' if os_name == 'windows' else ''}"


def Get_BuildVersion():
    """The version the server's agent builds were made with, or None when the server does not record one."""
    try:
        return (_get_downloads_dir() / 'VERSION').read_text().strip() or None
    except OSError:
        return None


def Get_Build(os_name, arch):
    """(file name, sha256) of the server's build for this platform, or None when the server has none."""
    name = Pick_File(os_name, arch)
    folder = _get_downloads_dir()
    sha = _parse_sha256sums(folder).get(name or '')
    return (name, sha) if name and sha and (folder / name).is_file() else None


@router.post('/hosts/{host_id}/update', dependencies=[Depends(Require_Role('admin'))])
async def Request_Update(request: Request, host_id: str):
    async with request.app.state.pool.connection() as conn:
        host = await (await conn.execute('SELECT id, name, os, arch, profile FROM hosts WHERE id = %s', (host_id,))).fetchone()
        if host is None:
            raise HTTPException(404, 'host not found')
        build = Get_Build(host['os'], host['arch'])
        if build is None:
            raise HTTPException(409, f"this server has no agent build for {host['os']}/{host['arch']}")
        pending = {'requested_at': datetime.now(timezone.utc).isoformat(), 'by': getattr(request.state.principal, 'name', None), 'file': build[0], 'sha256': build[1]}
        await conn.execute("UPDATE hosts SET profile = COALESCE(profile, '{}'::jsonb) || %s WHERE id = %s", (Jsonb({'update_pending': pending}), host_id))
        await Write_Audit(conn, request.state.principal, 'host.update.requested', host['name'], {'file': build[0]}, ip=Get_ClientIp(request))
        await Send_Event(conn, 'host.update.pending', host_id=host_id, payload={'host': host['name']})
        await conn.commit()
    return JSONResponse({'pending': True, 'file': build[0]}, status_code=202)


@router.delete('/hosts/{host_id}/update', dependencies=[Depends(Require_Role('admin'))])
async def Cancel_Update(request: Request, host_id: str):
    async with request.app.state.pool.connection() as conn:
        host = await (await conn.execute('SELECT name FROM hosts WHERE id = %s', (host_id,))).fetchone()
        if host is None:
            raise HTTPException(404, 'host not found')
        await conn.execute("UPDATE hosts SET profile = COALESCE(profile, '{}'::jsonb) - 'update_pending' WHERE id = %s", (host_id,))
        await Write_Audit(conn, request.state.principal, 'host.update.cancelled', host['name'], {}, ip=Get_ClientIp(request))
        await conn.commit()
    return {'pending': False}


async def Clear_Pending(conn, host, last):
    await conn.execute("UPDATE hosts SET profile = (COALESCE(profile, '{}'::jsonb) - 'update_pending') || %s WHERE id = %s", (Jsonb({'last_update': last}), host['id']))
    await Send_Event(conn, 'host.updated' if last.get('ok') else 'host.update.failed', host_id=host['id'], payload={'host': host['name'], **last})


async def Push_Updates(app, conn):
    """Called every scheduler tick: send a pending update to each host that is online and idle, and finish the ones whose agent now runs the new build."""
    rows = await (await conn.execute("SELECT id, name, profile, hardware FROM hosts WHERE profile ? 'update_pending'")).fetchall()
    for host in rows:
        pending = host['profile']['update_pending']
        running_sha = ((host['hardware'] or {}).get('agent') or {}).get('sha256')
        if running_sha and running_sha == pending.get('sha256'):
            await Clear_Pending(conn, host, {'ok': True, 'at': datetime.now(timezone.utc).isoformat(), 'file': pending.get('file')})
            continue
        hid = str(host['id'])
        if not app.state.agents.Is_Online(hid):
            continue
        if await (await conn.execute("SELECT 1 FROM jobs WHERE host_id = %s AND status = 'running'", (host['id'],))).fetchone():
            continue   # wait for the run to end; nothing is interrupted
        if time.time() - float(pending.get('sent_epoch') or 0) < RESEND_SECONDS:
            continue
        sent = await app.state.agents.Send(hid, {'type': 'agent.update', 'file': pending['file'], 'path': '/downloads/' + pending['file'], 'sha256': pending['sha256']})
        if sent:
            pending['sent_epoch'] = time.time()
            await conn.execute("UPDATE hosts SET profile = profile || %s WHERE id = %s", (Jsonb({'update_pending': pending}), host['id']))


async def Record_Result(conn, host, message):
    """The agent's answer to an update request. A failure is recorded and unblocks the host's jobs."""
    if message.get('ok'):
        return   # the new build says hello soon; Push_Updates finishes the request then
    await Clear_Pending(conn, host, {'ok': False, 'at': datetime.now(timezone.utc).isoformat(), 'error': str(message.get('error') or 'unknown error')[:300]})
