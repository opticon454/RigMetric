"""API keys for the engines on a machine (a local model server that wants a bearer token).

A key is written once, never returned, and never put in the database: it lives in a file in the managed secrets folder, one per host and engine,
readable only by the server's user. The server sends a host's keys to its agent over the agent connection, and the agent keeps them in memory only.
"""
import base64
import os
import pathlib
import tempfile

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from .auth import Get_ClientIp, Require_Role, Write_Audit

router = APIRouter(prefix='/api/hosts', dependencies=[Depends(Require_Role('admin'))])
MAX_KEY = 4096


def Host_Folder(host_id):
    return pathlib.Path(os.environ.get('RIGMETRIC_MANAGED_SECRETS_DIR', '/var/lib/rigmetric/secrets')) / 'engine-keys' / str(host_id)


def Engine_File(host_id, engine):
    """The engine's name, encoded so any name is a safe file name and the file list still says which engines have a key."""
    return Host_Folder(host_id) / base64.urlsafe_b64encode(engine.encode()).decode().rstrip('=')


def Decode_Name(file_name):
    return base64.urlsafe_b64decode(file_name + '=' * (-len(file_name) % 4)).decode()


def Get_Keys(host_id):
    """Every key set for a host, by engine name. For the agent connection only; no route returns these."""
    folder, keys = Host_Folder(host_id), {}
    if not folder.is_dir():
        return keys
    for path in folder.iterdir():
        if path.is_file() and not path.is_symlink() and not path.name.startswith('.'):
            try:
                value = path.read_text().strip()
                if value:
                    keys[Decode_Name(path.name)] = value
            except (OSError, ValueError):
                continue
    return keys


def Save_Key(host_id, engine, key):
    path = Engine_File(host_id, engine)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent, prefix='.', delete=False) as out:
            temporary = pathlib.Path(out.name)
            os.chmod(temporary, 0o600)
            out.write(key.encode())
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def Remove_Key(host_id, engine):
    Engine_File(host_id, engine).unlink(missing_ok=True)


def Remove_HostKeys(host_id):
    folder = Host_Folder(host_id)
    if folder.is_dir():
        for path in folder.iterdir():
            path.unlink(missing_ok=True)
        folder.rmdir()


def Group_Engines(hardware):
    """Model profiles at the same engine endpoint share one credential."""
    reported = ((hardware or {}).get('agent') or {}).get('engines') or []
    endpoints = {}
    for engine in reported:
        if engine.get('name') and not engine.get('cloud'):
            url = (engine.get('base_url') or '').rstrip('/')
            identity = (engine.get('engine'), url) if url else (None, engine['name'])
            endpoints.setdefault(identity, []).append(engine)
    groups = []
    for engines in endpoints.values():
        engines = sorted(engines, key=lambda e: e['name'])
        names = [e['name'] for e in engines]
        prefixes = {n.split('--', 1)[0] for n in names}
        name = next(iter(prefixes)) if len(prefixes) == 1 and '' not in prefixes else names[0]
        groups.append({'name': name, 'engine': engines[0].get('engine'), 'base_url': engines[0].get('base_url'), 'profiles': names})
    names = [g['name'] for g in groups]
    for group in groups:
        if names.count(group['name']) > 1:
            group['name'] = group['profiles'][0]
    return groups


def Group_Names(group):
    return set(group['profiles']) | {group['name']}


async def Get_DeliveryKeys(app, host_id):
    """Expand a shared endpoint key to profile names understood by existing agents."""
    keys = Get_Keys(host_id)
    async with app.state.pool.connection() as conn:
        host = await Find_Host(conn, host_id)
    for group in Group_Engines(host['hardware']):
        names = Group_Names(group)
        values = {keys[n] for n in names if n in keys}
        if len(values) == 1:
            for name in names:
                keys[name] = next(iter(values))
    return keys


async def Push_Keys(app, host_id):
    """Tell a connected agent which keys it has now (the full set, so a removed key disappears too)."""
    await app.state.agents.Send(str(host_id), {'type': 'engine.keys', 'keys': await Get_DeliveryKeys(app, host_id)})


async def Find_Host(conn, host_id):
    try:
        host = await (await conn.execute('SELECT id, name, hardware, profile FROM hosts WHERE id = %s', (host_id,))).fetchone()
    except Exception:   # not a uuid
        host = None
    if host is None:
        raise HTTPException(404, 'host not found')
    return host


@router.get('/{host_id}/engine-keys')
async def List_EngineKeys(request: Request, host_id: str):
    """The engines the agent reported, and whether each has a key. Never the key."""
    async with request.app.state.pool.connection() as conn:
        host = await Find_Host(conn, host_id)
    keys = Get_Keys(host_id)
    groups = Group_Engines(host['hardware'])
    rows = []
    known = set()
    for group in groups:
        names = Group_Names(group)
        known.update(names)
        values = {keys[n] for n in names if n in keys}
        rows.append({**group, 'has_key': bool(values), 'key_conflict': len(values) > 1})
    rows += [{'name': n, 'engine': None, 'base_url': None, 'has_key': True, 'detected': False} for n in sorted(set(keys) - known)]
    return {'engines': rows}


@router.put('/{host_id}/engine-keys/{engine}')
async def Set_EngineKey(request: Request, host_id: str, engine: str, body: dict = Body(...)):
    key = str(body.get('key', '')).strip()
    if not key or len(key) > MAX_KEY or '\n' in key or '\r' in key:
        raise HTTPException(422, f'a key of up to {MAX_KEY} characters, on one line, is required')
    if not engine or len(engine) > 120:
        raise HTTPException(422, 'the engine name is not valid')
    async with request.app.state.pool.connection() as conn:
        host = await Find_Host(conn, host_id)
        Check_CloudKeyRoute(host, engine)
        group = next((g for g in Group_Engines(host['hardware']) if engine in Group_Names(g)), None)
        name = group['name'] if group else engine
        Save_Key(host_id, name, key)
        for alias in Group_Names(group) - {name} if group else ():
            Remove_Key(host_id, alias)
        await Write_Audit(conn, request.state.principal, 'engine_key.set', f"{host['name']}/{engine}", {}, Get_ClientIp(request))
        await conn.commit()
    await Push_Keys(request.app, host_id)
    return {'engine': engine, 'has_key': True}


@router.delete('/{host_id}/engine-keys/{engine}', status_code=204)
async def Delete_EngineKey(request: Request, host_id: str, engine: str):
    async with request.app.state.pool.connection() as conn:
        host = await Find_Host(conn, host_id)
        Check_CloudKeyRoute(host, engine)
        group = next((g for g in Group_Engines(host['hardware']) if engine in Group_Names(g)), None)
        for name in Group_Names(group) if group else (engine,):
            Remove_Key(host_id, name)
        await Write_Audit(conn, request.state.principal, 'engine_key.removed', f"{host['name']}/{engine}", {}, Get_ClientIp(request))
        await conn.commit()
    await Push_Keys(request.app, host_id)


def Check_CloudKeyRoute(host, engine):
    if (host.get('profile') or {}).get('cloud') or engine.startswith('cloud-'):
        from .cloud_providers import Require_CloudAccess
        Require_CloudAccess()
        raise HTTPException(422, 'manage cloud provider keys under Settings, Cloud providers')
