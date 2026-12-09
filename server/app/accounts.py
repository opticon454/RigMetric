"""Sign-in endpoints for every mode, accounts (multi-user mode only), the API token of the single-user modes, and the audit log."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from psycopg.types.json import Jsonb  # noqa: F401  (kept for audit detail helpers)

from . import auth
from .auth import (ACCESS_PREFIX, DEFAULT_USER_ID, LOCKED_PASSWORD, ROLES, SESSION_COOKIE, SESSION_HOURS, TOKEN_PREFIX, Check_PasswordRules, Get_ClientIp, Get_TokenHash, Hash_Password, Make_Token,
                   Principal, Require_Auth, Require_Multi, Require_Role, Test_AccessPassword, Test_Password, Write_Audit, limiter)
from .events import Dump_Json

public = APIRouter(prefix='/api/auth')
router = APIRouter(prefix='/api', dependencies=[Depends(Require_Auth)])


def Json(data, status=200):
    return JSONResponse(content=__import__('json').loads(Dump_Json(data)), status_code=status)


def Require_FullAuthority(principal):
    """A token limited to its owner's items cannot make or reset tokens or change a password: that would let it escape the limit."""
    if principal.scope == 'user':
        raise HTTPException(403, 'this token is limited to items created by its owner')


def Public_User(row):
    return {'id': row['id'], 'username': row['username'], 'display_name': row['display_name'], 'role': row['role'], 'disabled': row['disabled'],
            'must_change_password': row['must_change_password'], 'created_at': row['created_at'], 'last_login': row['last_login']}


def Set_SessionCookie(request, response, token):
    secure = request.url.scheme == 'https' or request.headers.get('x-forwarded-proto') == 'https'
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_HOURS * 3600, httponly=True, samesite='lax', secure=secure, path='/')


async def Start_Session(request, conn, user_id):
    token = Make_Token()
    await conn.execute('INSERT INTO sessions (token_hash, user_id, expires_at, ip, user_agent) VALUES (%s, %s, now() + make_interval(hours => %s), %s, %s)',
                       (Get_TokenHash(token), user_id, SESSION_HOURS, Get_ClientIp(request), (request.headers.get('user-agent') or '')[:200]))
    await conn.execute('UPDATE users SET last_login = now() WHERE id = %s', (user_id,))
    await conn.execute('DELETE FROM sessions WHERE expires_at < now()')
    return token


async def Count_Admins(conn, excluding=None):
    row = await (await conn.execute("SELECT count(*) AS n FROM users WHERE role = 'admin' AND NOT disabled AND (%s::uuid IS NULL OR id <> %s::uuid)", (excluding, excluding))).fetchone()
    return row['n']


async def Start_SharedSession(request, conn):
    token = Make_Token()
    await conn.execute('INSERT INTO access_sessions (token_hash, expires_at, ip, user_agent) VALUES (%s, now() + make_interval(hours => %s), %s, %s)',
                       (Get_TokenHash(token), SESSION_HOURS, Get_ClientIp(request), (request.headers.get('user-agent') or '')[:200]))
    await conn.execute('DELETE FROM access_sessions WHERE expires_at < now()')
    return token


@public.get('/status')
async def Get_Status(request: Request):
    """Open: what the sign-in page needs to know before anyone is signed in. mode is multi, shared, open or off (development)."""
    mode = auth.Get_AuthMode()
    if mode in ('off', 'open', 'shared'):
        return {'auth': 'off' if mode in ('off', 'open') else 'on', 'mode': mode, 'setup_required': False}
    async with request.app.state.pool.connection() as conn:
        users = (await (await conn.execute('SELECT count(*) AS n FROM users WHERE password_hash <> %s', (LOCKED_PASSWORD,))).fetchone())['n']   # the locked default user does not count
    return {'auth': 'on', 'mode': mode, 'setup_required': users == 0}


async def Sign_In_Shared(request: Request, body: dict):
    """The shared access password: one field, no accounts."""
    key = (Get_ClientIp(request), '')
    if not limiter.Check(key):
        raise HTTPException(429, 'too many failed attempts: wait a few minutes')
    async with request.app.state.pool.connection() as conn:
        if not Test_AccessPassword(str(body.get('password', ''))):
            limiter.Fail(key)
            await Write_Audit(conn, Principal('unknown', 'viewer'), 'login.failed', None, ip=Get_ClientIp(request))
            await conn.commit()
            raise HTTPException(401, 'wrong password')
        limiter.Clear(key)
        token = await Start_SharedSession(request, conn)
        await Write_Audit(conn, Principal('web', 'admin', None, 'session'), 'login', ip=Get_ClientIp(request))
        await conn.commit()
    out = Json({'user': {'username': 'web', 'display_name': 'Owner', 'role': 'admin'}})
    Set_SessionCookie(request, out, token)
    return out


@public.post('/login')
async def Sign_In(request: Request, response: Response, body: dict = Body(...)):
    mode = auth.Get_AuthMode()
    if mode == 'shared':
        return await Sign_In_Shared(request, body)
    if mode != 'multi':
        raise HTTPException(409, 'this server has no sign-in (open access, or RIGMETRIC_AUTH=off)')
    username, password = str(body.get('username', '')).strip(), str(body.get('password', ''))
    key = (Get_ClientIp(request), username.lower())
    if not limiter.Check(key):
        raise HTTPException(429, 'too many failed attempts: wait a few minutes')
    async with request.app.state.pool.connection() as conn:
        user = await (await conn.execute('SELECT * FROM users WHERE lower(username) = lower(%s)', (username,))).fetchone()
        ok = bool(user) and not user['disabled'] and Test_Password(password, user['password_hash'])
        if user is None:
            await auth.Burn_PasswordTime(password)
        if not ok:
            limiter.Fail(key)
            await Write_Audit(conn, Principal(username or 'unknown', 'viewer'), 'login.failed', username, ip=Get_ClientIp(request))
            await conn.commit()
            raise HTTPException(401, 'wrong username or password')   # the same answer for a wrong name, a wrong password and a disabled account
        limiter.Clear(key)
        token = await Start_Session(request, conn, user['id'])
        await Write_Audit(conn, Principal(user['username'], user['role'], str(user['id'])), 'login', ip=Get_ClientIp(request))
        await conn.commit()
    out = Json({'user': Public_User(user)})
    Set_SessionCookie(request, out, token)
    return out


@public.post('/setup')
async def First_Time_Setup(request: Request, body: dict = Body(...)):
    """Create the first administrator. Open to whoever reaches a new server first, and only while there are no accounts."""
    if auth.Get_AuthMode() != 'multi':
        raise HTTPException(409, 'accounts are off on this server (RIGMETRIC_MULTI_USER is not true)')
    username, password = str(body.get('username', '')).strip(), str(body.get('password', ''))
    problem = Check_PasswordRules(password, username)
    if not username or problem:
        raise HTTPException(422, problem or 'a username is required')
    async with request.app.state.pool.connection() as conn:
        await conn.execute('SELECT pg_advisory_xact_lock(727303)')   # two people submitting at once: one wins, the other is told setup is done
        if (await (await conn.execute('SELECT count(*) AS n FROM users WHERE password_hash <> %s', (LOCKED_PASSWORD,))).fetchone())['n'] > 0:
            raise HTTPException(409, 'setup has already been done: sign in instead')
        # The default user already owns every run made so far: the first administrator is that account, with a name and a password.
        user = await (await conn.execute("UPDATE users SET username = %s, display_name = %s, password_hash = %s, role = 'admin', disabled = false WHERE id = %s RETURNING *",
                                         (username, str(body.get('display_name') or username), Hash_Password(password), DEFAULT_USER_ID))).fetchone()
        if user is None:
            user = await (await conn.execute("INSERT INTO users (id, username, display_name, password_hash, role) VALUES (%s, %s, %s, %s, 'admin') RETURNING *",
                                             (DEFAULT_USER_ID, username, str(body.get('display_name') or username), Hash_Password(password)))).fetchone()
        token = await Start_Session(request, conn, user['id'])
        await Write_Audit(conn, Principal(user['username'], 'admin', str(user['id'])), 'setup', username, ip=Get_ClientIp(request))
        await conn.commit()
    out = Json({'user': Public_User(user)}, 201)
    Set_SessionCookie(request, out, token)
    return out


@router.get('/auth/me')
async def Get_Me(request: Request):
    p = request.state.principal
    mode = auth.Get_AuthMode()
    return {'username': p.username, 'display_name': p.display_name or p.username, 'role': p.role, 'via': p.via, 'must_change_password': p.must_change_password,
            'multi_user': auth.Multi_User(), 'mode': mode, 'scope': p.scope, 'user_id': p.user_id}


@router.get('/user-names')
async def Get_UserNames(request: Request):
    """Display names by user id, for every signed-in caller: the database records ids, the interface shows the current name."""
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute('SELECT id, display_name FROM users')).fetchall()
    return Json({str(r['id']): r['display_name'] for r in rows})


@router.patch('/auth/me')
async def Change_Own_Name(request: Request, body: dict = Body(...)):
    """Change your own display name. Runs keep pointing at you, so every place that shows who started something shows the new name."""
    p = request.state.principal
    Require_FullAuthority(p)
    name = str(body.get('display_name', '')).strip()
    if not name or len(name) > 60 or not p.user_id:
        raise HTTPException(422, 'a display name of up to 60 characters is required')
    async with request.app.state.pool.connection() as conn:
        await conn.execute('UPDATE users SET display_name = %s WHERE id = %s', (name, p.user_id))
        await Write_Audit(conn, p, 'user.renamed', p.username, {'display_name': name}, Get_ClientIp(request))
        await conn.commit()
    return {'display_name': name}


@router.post('/auth/logout')
async def Sign_Out(request: Request, response: Response):
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        async with request.app.state.pool.connection() as conn:
            await conn.execute('DELETE FROM access_sessions WHERE token_hash = %s' if auth.Get_AuthMode() == 'shared' else 'DELETE FROM sessions WHERE token_hash = %s', (Get_TokenHash(cookie),))
            await Write_Audit(conn, request.state.principal, 'logout', ip=Get_ClientIp(request))
            await conn.commit()
    response.delete_cookie(SESSION_COOKIE, path='/')
    return {'ok': True}


@router.post('/auth/password')
async def Change_Own_Password(request: Request, body: dict = Body(...)):
    p = request.state.principal
    Require_FullAuthority(p)
    if not p.user_id:
        raise HTTPException(409, 'this sign-in has no account password to change')
    new = str(body.get('new_password', ''))
    problem = Check_PasswordRules(new, p.username)
    if problem:
        raise HTTPException(422, problem)
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute('SELECT password_hash FROM users WHERE id = %s', (p.user_id,))).fetchone()
        if not Test_Password(str(body.get('current_password', '')), row['password_hash']):
            raise HTTPException(403, 'the current password is wrong')
        await conn.execute('UPDATE users SET password_hash = %s, must_change_password = false WHERE id = %s', (Hash_Password(new), p.user_id))
        keep = Get_TokenHash(request.cookies.get(SESSION_COOKIE, ''))
        await conn.execute('DELETE FROM sessions WHERE user_id = %s AND token_hash <> %s', (p.user_id, keep))   # other browsers must sign in again
        await Write_Audit(conn, p, 'password.changed', p.username, ip=Get_ClientIp(request))
        await conn.commit()
    return {'ok': True}


# ---- personal API tokens --------------------------------------------------------------------------------------------------------------------

@router.get('/auth/tokens')
async def List_Own_Tokens(request: Request):
    p = request.state.principal
    if not p.user_id:
        return []
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute('SELECT id, name, scope, created_at, expires_at, last_used, revoked_at FROM api_tokens WHERE user_id = %s ORDER BY created_at DESC', (p.user_id,))).fetchall()
    return Json(rows)


@router.post('/auth/tokens', status_code=201)
async def Create_Token(request: Request, body: dict = Body(...)):
    p = request.state.principal
    if not p.user_id:
        raise HTTPException(409, 'create a user account first; tokens belong to people')
    Require_FullAuthority(p)
    name = str(body.get('name', '')).strip()
    if not name:
        raise HTTPException(422, 'a token needs a name, for example the tool that will use it')
    scope = body.get('scope') or ('system' if p.Allows('admin') else 'user')
    if scope not in ('system', 'user'):
        raise HTTPException(422, "scope must be 'system' or 'user'")
    if scope == 'system' and not p.Allows('admin'):
        raise HTTPException(403, 'only an administrator can make a token that controls the whole system')
    days = body.get('expires_days')
    token = Make_Token(TOKEN_PREFIX)
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute('INSERT INTO api_tokens (user_id, name, scope, token_hash, expires_at) VALUES (%s, %s, %s, %s, %s) RETURNING id',
                                        (p.user_id, name, scope, Get_TokenHash(token), (datetime.now(timezone.utc) + timedelta(days=int(days))) if days else None))).fetchone()
        await Write_Audit(conn, p, 'token.created', name, {'token_id': str(row['id']), 'scope': scope}, Get_ClientIp(request))
        await conn.commit()
    note = 'This token is shown once. It acts with your role everywhere.' if scope == 'system' else 'This token is shown once. It can only change what you created.'
    return Json({'id': row['id'], 'name': name, 'scope': scope, 'token': token, 'note': note}, 201)


@router.patch('/auth/tokens/{token_id}')
async def Rename_Token(request: Request, token_id: str, body: dict = Body(...)):
    """Give one of your tokens another name."""
    p = request.state.principal
    name = Clean_TokenName(body)
    async with request.app.state.pool.connection() as conn:
        old = await (await conn.execute('SELECT name FROM api_tokens WHERE id = %s AND user_id = %s AND revoked_at IS NULL', (token_id, p.user_id))).fetchone()
        if old is None:
            raise HTTPException(404, 'token not found')
        await conn.execute('UPDATE api_tokens SET name = %s WHERE id = %s', (name, token_id))
        await Write_Audit(conn, p, 'token.renamed', name, {'token_id': token_id, 'from': old['name']}, Get_ClientIp(request))
        await conn.commit()
    return {'id': token_id, 'name': name}


@router.post('/auth/tokens/{token_id}/reset')
async def Reset_Token(request: Request, token_id: str):
    """A new secret for one of your tokens (same name and scope): the old one stops working at once. Shown once."""
    p = request.state.principal
    Require_FullAuthority(p)
    token = Make_Token(TOKEN_PREFIX)
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute('UPDATE api_tokens SET token_hash = %s, last_used = NULL WHERE id = %s AND user_id = %s AND revoked_at IS NULL RETURNING name, scope',
                                        (Get_TokenHash(token), token_id, p.user_id))).fetchone()
        if row is None:
            raise HTTPException(404, 'token not found')
        await Write_Audit(conn, p, 'token.reset', row['name'], {'token_id': token_id, 'scope': row['scope']}, Get_ClientIp(request))
        await conn.commit()
    return Json({'id': token_id, 'name': row['name'], 'scope': row['scope'], 'token': token, 'note': 'This token is shown once. The old one no longer works.'})


@router.delete('/auth/tokens/{token_id}', status_code=204)
async def Revoke_Token(request: Request, token_id: str):
    p = request.state.principal
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute('UPDATE api_tokens SET revoked_at = now() WHERE id = %s AND (user_id = %s OR %s) AND revoked_at IS NULL RETURNING name',
                                        (token_id, p.user_id, p.Allows('admin')))).fetchone()
        if row is None:
            raise HTTPException(404, 'token not found')
        await Write_Audit(conn, p, 'token.revoked', row['name'], {'token_id': str(token_id)}, Get_ClientIp(request))
        await conn.commit()


# ---- user management (admin) ----------------------------------------------------------------------------------------------------------------

admin = APIRouter(prefix='/api', dependencies=[Depends(Require_Role('admin'))])


@admin.get('/users', dependencies=[Depends(Require_Multi)])
async def List_Users(request: Request):
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute('SELECT * FROM users ORDER BY lower(username)')).fetchall()
    return Json([Public_User(r) for r in rows])


@admin.post('/users', status_code=201, dependencies=[Depends(Require_Multi)])
async def Add_User(request: Request, body: dict = Body(...)):
    username, role = str(body.get('username', '')).strip(), body.get('role', 'viewer')
    password = str(body.get('password', ''))
    if not username or role not in ROLES:
        raise HTTPException(422, 'a username and a role (viewer, operator or admin) are required')
    problem = Check_PasswordRules(password, username)
    if problem:
        raise HTTPException(422, problem)
    async with request.app.state.pool.connection() as conn:
        try:
            user = await (await conn.execute('INSERT INTO users (username, display_name, password_hash, role, must_change_password) VALUES (%s, %s, %s, %s, %s) RETURNING *',
                                             (username, str(body.get('display_name') or username), Hash_Password(password), role, bool(body.get('must_change_password', True))))).fetchone()
        except Exception:
            raise HTTPException(409, 'that username is taken')
        await Write_Audit(conn, request.state.principal, 'user.created', username, {'role': role}, Get_ClientIp(request))
        await conn.commit()
    return Json(Public_User(user), 201)


@admin.patch('/users/{user_id}', dependencies=[Depends(Require_Multi)])
async def Update_User(request: Request, user_id: str, body: dict = Body(...)):
    sets, values, detail = [], [], {}
    async with request.app.state.pool.connection() as conn:
        user = await (await conn.execute('SELECT * FROM users WHERE id = %s', (user_id,))).fetchone()
        if user is None:
            raise HTTPException(404, 'user not found')
        losing_admin = user['role'] == 'admin' and not user['disabled'] and (body.get('role', 'admin') != 'admin' or body.get('disabled') is True)
        if losing_admin and await Count_Admins(conn, user_id) == 0:
            raise HTTPException(409, 'this is the last active administrator')
        if 'role' in body:
            if body['role'] not in ROLES:
                raise HTTPException(422, 'role must be viewer, operator or admin')
            sets.append('role = %s'); values.append(body['role']); detail['role'] = body['role']
        if 'display_name' in body:
            sets.append('display_name = %s'); values.append(str(body['display_name']))
        if 'disabled' in body:
            sets.append('disabled = %s'); values.append(bool(body['disabled'])); detail['disabled'] = bool(body['disabled'])
        if body.get('password'):
            problem = Check_PasswordRules(str(body['password']), user['username'])
            if problem:
                raise HTTPException(422, problem)
            sets += ['password_hash = %s', 'must_change_password = %s']; values += [Hash_Password(str(body['password'])), bool(body.get('must_change_password', True))]
            detail['password'] = 'reset'
        if not sets:
            raise HTTPException(422, 'nothing to change')
        row = await (await conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = %s RETURNING *", values + [user_id])).fetchone()
        if detail.get('disabled') or detail.get('password') or 'role' in detail:
            await conn.execute('DELETE FROM sessions WHERE user_id = %s', (user_id,))   # a changed account signs in again
        if detail.get('disabled'):
            await conn.execute('UPDATE api_tokens SET revoked_at = now() WHERE user_id = %s AND revoked_at IS NULL', (user_id,))
        await Write_Audit(conn, request.state.principal, 'user.updated', user['username'], detail, Get_ClientIp(request))
        await conn.commit()
    return Json(Public_User(row))


@admin.delete('/users/{user_id}', status_code=204, dependencies=[Depends(Require_Multi)])
async def Remove_User(request: Request, user_id: str):
    async with request.app.state.pool.connection() as conn:
        user = await (await conn.execute('SELECT * FROM users WHERE id = %s', (user_id,))).fetchone()
        if user is None:
            raise HTTPException(404, 'user not found')
        if str(user['id']) == DEFAULT_USER_ID:
            raise HTTPException(409, 'the default user owns the runs made before accounts were turned on and cannot be removed')
        if user['role'] == 'admin' and not user['disabled'] and await Count_Admins(conn, user_id) == 0:
            raise HTTPException(409, 'this is the last active administrator')
        await conn.execute('DELETE FROM users WHERE id = %s', (user_id,))
        await Write_Audit(conn, request.state.principal, 'user.deleted', user['username'], ip=Get_ClientIp(request))
        await conn.commit()


# ---- the API tokens of the single-user modes --------------------------------------------------------------------------------------------------

def Require_SingleUser():
    if auth.Get_AuthMode() not in ('open', 'shared'):
        raise HTTPException(409, 'these tokens are for single-user mode; with accounts, make personal tokens under Account')


@admin.get('/access-tokens')
async def List_AccessTokens(request: Request):
    """The tokens that exist: name and dates only. A token itself is never stored, only a hash of it."""
    Require_SingleUser()
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute('SELECT id, name, created_at, last_used FROM access_tokens WHERE revoked_at IS NULL ORDER BY created_at DESC')).fetchall()
    return Json(rows)


@admin.post('/access-tokens', status_code=201)
async def Make_AccessToken(request: Request, body: dict = Body(...)):
    """Make a named API token for scripts and MCP. It is shown once; a lost token cannot be read back, only reset or removed."""
    Require_SingleUser()
    name = str(body.get('name', '')).strip()
    if not name or len(name) > 60:
        raise HTTPException(422, 'a token needs a name of up to 60 characters, for example the tool that will use it')
    token = Make_Token(ACCESS_PREFIX)
    async with request.app.state.pool.connection() as conn:
        if await (await conn.execute('SELECT 1 FROM access_tokens WHERE lower(name) = lower(%s) AND revoked_at IS NULL', (name,))).fetchone():
            raise HTTPException(409, 'a token with that name already exists')
        row = await (await conn.execute('INSERT INTO access_tokens (name, token_hash) VALUES (%s, %s) RETURNING id', (name, Get_TokenHash(token)))).fetchone()
        await Write_Audit(conn, request.state.principal, 'access_token.generated', name, {'token_id': str(row['id'])}, Get_ClientIp(request))
        await conn.commit()
    return Json({'id': row['id'], 'name': name, 'token': token, 'note': 'This token is shown once.'}, 201)


def Clean_TokenName(body):
    name = str(body.get('name', '')).strip()
    if not name or len(name) > 60:
        raise HTTPException(422, 'a token needs a name of up to 60 characters, for example the tool that will use it')
    return name


@admin.patch('/access-tokens/{token_id}')
async def Rename_AccessToken(request: Request, token_id: str, body: dict = Body(...)):
    """Give a token another name. The audit log shows the name a token has when it is used."""
    Require_SingleUser()
    name = Clean_TokenName(body)
    async with request.app.state.pool.connection() as conn:
        old = await (await conn.execute('SELECT name FROM access_tokens WHERE id = %s AND revoked_at IS NULL', (token_id,))).fetchone()
        if old is None:
            raise HTTPException(404, 'token not found')
        if await (await conn.execute('SELECT 1 FROM access_tokens WHERE lower(name) = lower(%s) AND revoked_at IS NULL AND id <> %s', (name, token_id))).fetchone():
            raise HTTPException(409, 'a token with that name already exists')
        await conn.execute('UPDATE access_tokens SET name = %s WHERE id = %s', (name, token_id))
        await Write_Audit(conn, request.state.principal, 'access_token.renamed', name, {'token_id': token_id, 'from': old['name']}, Get_ClientIp(request))
        await conn.commit()
    return {'id': token_id, 'name': name}


@admin.post('/access-tokens/{token_id}/reset')
async def Reset_AccessToken(request: Request, token_id: str):
    """A new secret for an existing token (same name): the old one stops working at once. Shown once."""
    Require_SingleUser()
    token = Make_Token(ACCESS_PREFIX)
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute('UPDATE access_tokens SET token_hash = %s, created_at = now(), last_used = NULL WHERE id = %s AND revoked_at IS NULL RETURNING name',
                                        (Get_TokenHash(token), token_id))).fetchone()
        if row is None:
            raise HTTPException(404, 'token not found')
        await Write_Audit(conn, request.state.principal, 'access_token.reset', row['name'], {'token_id': token_id}, Get_ClientIp(request))
        await conn.commit()
    return Json({'id': token_id, 'name': row['name'], 'token': token, 'note': 'This token is shown once. The old one no longer works.'})


@admin.delete('/access-tokens/{token_id}', status_code=204)
async def Remove_AccessToken(request: Request, token_id: str):
    Require_SingleUser()
    async with request.app.state.pool.connection() as conn:
        row = await (await conn.execute('UPDATE access_tokens SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL RETURNING name', (token_id,))).fetchone()
        if row is None:
            raise HTTPException(404, 'token not found')
        await Write_Audit(conn, request.state.principal, 'access_token.removed', row['name'], {'token_id': token_id}, Get_ClientIp(request))
        await conn.commit()


@admin.get('/audit')
async def Get_Audit(request: Request, limit: int = 200, username: str = '', action: str = ''):
    where, values = ['TRUE'], []
    if username:
        where.append('lower(username) = lower(%s)'); values.append(username)
    if action:
        where.append('action LIKE %s'); values.append(action + '%')
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute(f"SELECT id, ts, username, action, target, detail, ip, channel, token_name FROM audit_log WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT %s", values + [min(limit, 1000)])).fetchall()
    return Json(rows)
