"""AI settings management."""
from fastapi import APIRouter, Body, Depends, HTTPException, Request
from psycopg.types.json import Jsonb

from .auth import Require_Role, Write_Audit

MODES = ['read_only', 'plan', 'manual', 'accept_edits', 'auto', 'bypass']
MODE_RANK = {mode: idx for idx, mode in enumerate(MODES)}
REDACTED_KEYS = ('api_key_secret', 'key_present')   # never leave the saved secret reference in a response, audit or error


def Mode_Rank(mode: str) -> int:
    """Return the rank of a mode (higher = more permissive). Raises ValueError if invalid."""
    if mode not in MODE_RANK:
        raise ValueError(f'invalid max_mode: {mode}. Must be one of {MODES}')
    return MODE_RANK[mode]


router = APIRouter(prefix='/api/settings', dependencies=[Depends(Require_Role('admin'))])


async def Get_AiSettings(conn):
    cur = await conn.execute('SELECT value FROM app_settings WHERE key = %s', ('ai',))
    row = await cur.fetchone()
    settings = row['value'] if row else {}
    if 'allow_write' in settings:
        allow_write = settings.pop('allow_write')
        settings['max_mode'] = 'auto' if allow_write else 'read_only'
    return settings


def Redact_AiSettings(settings: dict) -> dict:
    """Copy of the settings that is safe to return: the saved API key secret reference never leaves the server."""
    return {k: v for k, v in settings.items() if k not in REDACTED_KEYS}


@router.get('/ai')
async def Get_AiSettingsEndpoint(request: Request):
    async with request.app.state.pool.connection() as conn:
        settings = await Get_AiSettings(conn)
    max_mode = settings.get('max_mode', 'read_only')
    try:
        Mode_Rank(max_mode)
    except ValueError:
        max_mode = 'read_only'
    safe = Redact_AiSettings(settings)
    safe['max_mode'] = max_mode
    return {'settings': safe, 'key_present': bool(settings.get('api_key_secret', ''))}


@router.put('/ai')
async def Update_AiSettings(request: Request, body: dict = Body(...)):
    base_url = body.get('base_url', '')
    if not isinstance(base_url, str) or not (base_url.startswith('http://') or base_url.startswith('https://')):
        raise HTTPException(422, 'base_url must start with http:// or https://')

    model = body.get('model', '')
    if not isinstance(model, str) or len(model) > 100:
        raise HTTPException(422, 'model must be a short string')

    # Omitting api_key_secret or leaving it blank keeps the saved reference. A new name replaces it,
    # and clearing it is deliberate: it takes the clear_api_key_secret flag, like the recovery token.
    api_key_input = body['api_key_secret'] if 'api_key_secret' in body else None
    if api_key_input is not None and (not isinstance(api_key_input, str) or len(api_key_input) > 100):
        raise HTTPException(422, 'api_key_secret must be a short string')

    clear_api_key_secret = body.get('clear_api_key_secret', False)
    if not isinstance(clear_api_key_secret, bool):
        raise HTTPException(422, 'clear_api_key_secret must be a boolean')
    if clear_api_key_secret and api_key_input:
        raise HTTPException(422, 'cannot replace and clear the api_key_secret in the same request')

    system_note = body.get('system_note', '')
    if not isinstance(system_note, str) or len(system_note) > 2000:
        raise HTTPException(422, 'system_note must be a string of max 2000 characters')

    max_steps = body.get('max_steps', 6)
    if not isinstance(max_steps, int) or max_steps < 1 or max_steps > 10:
        raise HTTPException(422, 'max_steps must be an integer between 1 and 10')

    enabled = body.get('enabled', False)
    if not isinstance(enabled, bool):
        raise HTTPException(422, 'enabled must be a boolean')

    max_mode = body.get('max_mode', 'read_only')
    if max_mode not in MODES:
        raise HTTPException(422, f'max_mode must be one of {MODES}')

    if max_mode == 'bypass':
        if not body.get('confirm_bypass'):
            raise HTTPException(400, 'to set max_mode to bypass, you must set confirm_bypass: true')

    async with request.app.state.pool.connection() as conn:
        existing = await Get_AiSettings(conn)
        if clear_api_key_secret:
            api_key_secret = ''
        elif api_key_input:
            api_key_secret = api_key_input
        else:
            api_key_secret = existing.get('api_key_secret', '')

        settings = {
            'enabled': enabled,
            'base_url': base_url,
            'model': model,
            'api_key_secret': api_key_secret,
            'system_note': system_note,
            'max_steps': max_steps,
            'max_mode': max_mode
        }

        await conn.execute(
            'INSERT INTO app_settings (key, value, updated_by) VALUES (%s, %s, %s) ON CONFLICT (key) DO UPDATE SET value = %s, updated_at = now(), updated_by = %s',
            ('ai', Jsonb(settings), request.state.principal.username, Jsonb(settings), request.state.principal.username)
        )
        await Write_Audit(conn, request.state.principal, 'ai_settings.updated', None, {
            'enabled': enabled,
            'base_url': base_url,
            'model': model,
            'system_note': system_note[:50] if system_note else None,
            'max_steps': max_steps,
            'max_mode': max_mode,
            'api_key_secret_present': bool(api_key_secret)
        }, ip=request.client.host if request.client else None)
        await conn.commit()

    return {'settings': Redact_AiSettings(settings), 'key_present': bool(api_key_secret)}
