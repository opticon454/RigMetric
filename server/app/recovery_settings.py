"""Shared Home Assistant connection and recovery defaults, with host overrides."""
import math
import os
import pathlib
import re
import tempfile
from urllib.parse import urlsplit
from typing import Any

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from psycopg.types.json import Jsonb

from .auth import Get_ClientIp, Require_Auth, Require_Role, Write_Audit
from .events import Send_Event

DEFAULT_POWER = {'enabled': False, 'dry_run': True, 'entity': '', 'off_seconds': 10}
DEFAULT_WATCHDOG = {'down_minutes': 5, 'recover_minutes': 10, 'max_cycles_6h': 3, 'probe': None, 'allow_agent_only': False}
LEGACY_CONNECTION_KEYS = ('url', 'token_secret', 'notify')
POWER_KEYS = set(DEFAULT_POWER) | {'selftest_entity', 'selftest_seconds', 'selftest_wait_seconds'}
router = APIRouter(prefix='/api/settings/recovery', dependencies=[Depends(Require_Auth)])


def Get_Secret(name):
    """Resolve a legacy secret reference without allowing file paths."""
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]{0,127}', name):
        return None
    if name in os.environ:
        return os.environ[name]
    directory = os.environ.get('RIGMETRIC_SECRETS_DIR')
    if directory:
        path = pathlib.Path(directory) / name
        if path.is_file() and not path.is_symlink():
            return path.read_text().strip()
    return None


def Get_ManagedTokenPath():
    return pathlib.Path(os.environ.get('RIGMETRIC_MANAGED_SECRETS_DIR', '/var/lib/rigmetric/secrets')) / 'home_assistant_token'


def Get_ManagedToken():
    path = Get_ManagedTokenPath()
    if path.is_symlink():
        return None
    try:
        return path.read_text().strip() or None
    except FileNotFoundError:
        return None
    except OSError:
        raise HTTPException(503, 'The Home Assistant token cannot be read from the server secret folder') from None


def Save_ManagedToken(token):
    path = Get_ManagedTokenPath()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent, prefix='.home_assistant_token.', delete=False) as out:
            temporary = pathlib.Path(out.name)
            os.chmod(temporary, 0o600)
            out.write(token.encode() if isinstance(token, str) else token)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


async def Get_RecoverySettings(conn):
    # Keep a connection and its token consistent with settings updates while callers read both.
    await conn.execute('SELECT pg_advisory_xact_lock_shared(727303)')
    row = await (await conn.execute('SELECT value FROM app_settings WHERE key = %s', ('recovery',))).fetchone()
    saved = row['value'] if row else {}
    ha = dict(saved.get('home_assistant') or {})
    legacy = row is None
    warning = None
    if legacy:
        rows = await (await conn.execute("SELECT profile->'power' AS power FROM hosts WHERE profile->'power' IS NOT NULL")).fetchall()
        connections = {tuple((r['power'] or {}).get(k) or '' for k in LEGACY_CONNECTION_KEYS) for r in rows if isinstance(r['power'], dict) and r['power'].get('url')}
        if len(connections) == 1:
            ha = dict(zip(LEGACY_CONNECTION_KEYS, connections.pop()))
        elif len(connections) > 1:
            warning = 'Hosts have different Home Assistant connections. Set one app-wide connection before using these settings.'
    return {'home_assistant': {'url': '', 'notify': '', **ha},
            'power': {**DEFAULT_POWER, **(saved.get('power') or {})},
            'watchdog': {**DEFAULT_WATCHDOG, **(saved.get('watchdog') or {})},
            'legacy_connection': legacy, 'connection_warning': warning}


def Get_EffectiveRecovery(settings, profile):
    profile = profile if isinstance(profile, dict) else {}
    overrides = profile.get('power') or {}
    power = {**settings['power'], **{k: v for k, v in overrides.items() if k not in LEGACY_CONNECTION_KEYS}}
    ha = settings['home_assistant']
    if settings.get('legacy_connection'):
        # Existing enabled profiles predate the safe global dry-run default.
        if overrides.get('enabled') and 'dry_run' not in overrides and not profile.get('recovery_overrides'):
            power['dry_run'] = False
        connection = {k: overrides.get(k) or ha.get(k) or '' for k in LEGACY_CONNECTION_KEYS}
    else:
        connection = {k: ha.get(k) or '' for k in LEGACY_CONNECTION_KEYS}
    power.update(connection)
    rules = {**settings['watchdog'], **(profile.get('watchdog') or {})}
    probe = rules.get('probe')
    if isinstance(probe, str):
        try:
            parsed = urlsplit('//' + probe)
            if not parsed.hostname or not parsed.port or parsed.path or parsed.username or parsed.password:
                raise ValueError('invalid legacy probe')
            rules['probe'] = {'host': parsed.hostname, 'port': parsed.port}
        except ValueError:
            rules['probe'] = None
            rules['allow_agent_only'] = False
            power['enabled'] = False
    return {'power': power, 'watchdog': rules}


def Get_RecoveryToken(power):
    token = Get_ManagedToken() or Get_Secret(power.get('token_secret'))
    if token and (len(token) > 8192 or not token.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in token)):
        return None
    return token


def Get_PublicRecovery(settings):
    ha = settings['home_assistant']
    return {**settings, 'home_assistant': {'url': ha.get('url', ''), 'notify': ha.get('notify', ''),
                                          'token_present': bool(Get_RecoveryToken(ha))}}


def Test_RecoverySection(section, values, *, host=False):
    """Validate only supplied values, so an absent key continues to inherit."""
    if values is None and host:
        return {}
    if not isinstance(values, dict):
        raise HTTPException(422, f'{section} must be an object')
    allowed = POWER_KEYS if section == 'power' else set(DEFAULT_WATCHDOG)
    if set(values) - allowed:
        raise HTTPException(422, f'unsupported {section} setting')
    clean = {}
    for key, value in values.items():
        if value is None and host and key != 'probe':
            continue
        if key in ('enabled', 'dry_run', 'allow_agent_only'):
            valid = isinstance(value, bool)
        elif key in ('entity', 'selftest_entity'):
            valid = isinstance(value, str) and (value == '' or bool(re.fullmatch(r'switch\.[a-z0-9_]+', value)))
        elif key == 'probe':
            if value is None:
                clean[key] = None
                continue
            valid = isinstance(value, dict) and not (set(value) - {'host', 'port', 'expect', 'timeout_seconds'})
            valid = valid and isinstance(value.get('host'), str) and bool(value['host'].strip()) and len(value['host']) <= 253 and not re.search(r'[\s/@?#]', value['host'])
            valid = valid and isinstance(value.get('port'), int) and not isinstance(value['port'], bool) and 1 <= value['port'] <= 65535
            valid = valid and isinstance(value.get('expect', ''), str) and len(value.get('expect', '')) <= 64
            timeout = value.get('timeout_seconds', 5) if isinstance(value, dict) else None
            valid = valid and isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and math.isfinite(timeout) and 0 < timeout <= 60
        else:
            valid = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 < value <= 10080
            if key == 'max_cycles_6h':
                valid = valid and isinstance(value, int) and value <= 100
        if not valid:
            raise HTTPException(422, f'invalid {section}.{key}')
        clean[key] = value
    return clean


def Test_HostRecovery(body, existing):
    result = dict(body)
    for section in ('power', 'watchdog'):
        if section not in body:
            continue
        values = body[section]
        clean = Test_RecoverySection(section, values, host=True)
        if section == 'power':
            previous = existing.get('power') or {}
            clean = {**{k: previous[k] for k in LEGACY_CONNECTION_KEYS if k in previous}, **clean}
        result[section] = clean
        if section == 'power':
            result['recovery_overrides'] = True
    return result


@router.get('')
async def Get_RecoverySettingsEndpoint(request: Request):
    async with request.app.state.pool.connection() as conn:
        settings = await Get_RecoverySettings(conn)
        return Get_PublicRecovery(settings)


@router.put('', dependencies=[Depends(Require_Role('admin'))])
async def Update_RecoverySettings(request: Request, body: Any = Body(...)):
    if not isinstance(body, dict):
        raise HTTPException(422, 'recovery settings must be an object')
    if set(body) - {'home_assistant', 'power', 'watchdog'}:
        raise HTTPException(422, 'unsupported recovery setting')
    supplied = body.get('home_assistant', {})
    if not isinstance(supplied, dict) or set(supplied) - {'url', 'notify', 'token', 'clear_token'}:
        raise HTTPException(422, 'invalid Home Assistant settings')
    token = supplied.get('token', '')
    clear = supplied.get('clear_token', False)
    if not isinstance(token, str) or len(token) > 8192 or (token and (not token.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in token))) or not isinstance(clear, bool) or (clear and token.strip()):
        raise HTTPException(422, 'invalid Home Assistant token update')
    async with request.app.state.pool.connection() as conn:
        await conn.execute('SELECT pg_advisory_xact_lock(727303)')
        settings = await Get_RecoverySettings(conn)
        if settings['connection_warning'] and not supplied.get('url'):
            raise HTTPException(422, settings['connection_warning'])
        ha = {**settings['home_assistant'], **{k: v for k, v in supplied.items() if k in ('url', 'notify')}}
        url = ha.get('url', '')
        if not isinstance(url, str):
            raise HTTPException(422, 'Home Assistant address must be a URL')
        try:
            parsed = urlsplit(url)
            valid_url = not url or (parsed.scheme in ('http', 'https') and parsed.hostname and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment and parsed.port != 0 and not any(c.isspace() or ord(c) < 32 for c in url))
        except ValueError:
            valid_url = False
        if not valid_url:
            raise HTTPException(422, 'Home Assistant address must start with http:// or https:// and have no credentials, query or fragment')
        notify = ha.get('notify', '')
        if not isinstance(notify, str) or (notify and not re.fullmatch(r'(?:notify\.)?[a-z0-9_]+', notify)):
            raise HTTPException(422, 'notification destination must be a Home Assistant notification action')
        ha['url'] = url.rstrip('/')
        ha['notify'] = notify.removeprefix('notify.')
        power = {**settings['power'], **Test_RecoverySection('power', body.get('power', {}))}
        rules = {**settings['watchdog'], **Test_RecoverySection('watchdog', body.get('watchdog', {}))}
        if clear or token.strip():
            ha.pop('token_secret', None)
        saved = {'home_assistant': ha, 'power': power, 'watchdog': rules}
        token_changed = bool(token.strip() or clear)
        previous_token = None
        if token_changed:
            path = Get_ManagedTokenPath()
            if path.is_symlink():
                raise HTTPException(503, 'The managed Home Assistant token must not be a symbolic link')
            try:
                previous_token = path.read_bytes() if path.exists() else None
            except OSError:
                raise HTTPException(503, 'Home Assistant token could not be updated in the server secret folder') from None
        token_updated = False
        try:
            if settings['legacy_connection']:
                await conn.execute("""UPDATE hosts SET profile = jsonb_set(profile, '{power,dry_run}', 'false'::jsonb)
                                      WHERE profile->'power'->'enabled' = 'true'::jsonb AND NOT (profile->'power' ? 'dry_run')
                                        AND profile->'recovery_overrides' IS DISTINCT FROM 'true'::jsonb""")
            await conn.execute('INSERT INTO app_settings (key, value, updated_by) VALUES (%s, %s, %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now(), updated_by = EXCLUDED.updated_by',
                               ('recovery', Jsonb(saved), request.state.principal.username))
            await Write_Audit(conn, request.state.principal, 'recovery_settings.updated', None, {'sections': list(body), 'token_changed': token_changed}, Get_ClientIp(request))
            await Send_Event(conn, 'settings.updated', payload={'section': 'recovery'})
            if token_changed:
                try:
                    if token.strip():
                        Save_ManagedToken(token.strip())
                    else:
                        Get_ManagedTokenPath().unlink(missing_ok=True)
                    token_updated = True
                except OSError:
                    raise HTTPException(503, 'Home Assistant token could not be updated in the server secret folder') from None
            await conn.commit()
        except BaseException:
            if token_updated:
                if previous_token is None:
                    Get_ManagedTokenPath().unlink(missing_ok=True)
                else:
                    Save_ManagedToken(previous_token)
            raise
    return Get_PublicRecovery({**saved, 'legacy_connection': False, 'connection_warning': None})


@router.get('/options', dependencies=[Depends(Require_Role('admin'))])
async def Get_HomeAssistantOptions(request: Request):
    async with request.app.state.pool.connection() as conn:
        settings = await Get_RecoverySettings(conn)
        ha = settings['home_assistant']
        token = Get_RecoveryToken(ha)
    if not ha.get('url') or not token:
        raise HTTPException(422, 'Save the Home Assistant address and access token first')
    try:
        async with httpx.AsyncClient(base_url=ha['url'], headers={'Authorization': f'Bearer {token}'}, timeout=15,
                                     transport=getattr(request.app.state, 'ha_transport', None)) as client:
            states = await client.get('/api/states')
            states.raise_for_status()
            services = await client.get('/api/services')
            services.raise_for_status()
        switches = [{'entity_id': s['entity_id'], 'name': (s.get('attributes') or {}).get('friendly_name') or s['entity_id']}
                    for s in states.json() if isinstance(s, dict) and isinstance(s.get('entity_id'), str) and s['entity_id'].startswith('switch.')]
        notifications = [{'service': name, 'name': details.get('name') or name}
                         for domain in services.json() if domain.get('domain') == 'notify'
                         for name, details in domain.get('services', {}).items()]
        return {'switches': sorted(switches, key=lambda x: x['name']), 'notifications': sorted(notifications, key=lambda x: x['name'])}
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError):
        raise HTTPException(502, 'Could not load Home Assistant switches and notification actions; check the address, token and connection') from None
