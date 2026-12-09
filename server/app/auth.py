"""How callers are recognised. Three modes, chosen by environment variables:

  multi   RIGMETRIC_MULTI_USER=true. Accounts, roles, personal API tokens and the By column.
            viewer    read everything (results, dashboards, hosts, jobs).
            operator  also build plans, queue, cancel and schedule runs.
            admin     also add and remove hosts, change host settings (maintenance, power control), manage users and read the audit log.
  shared  RIGMETRIC_SHARED_SECRET=true (and multi-user off). One access password opens the web interface; everyone who has it is an administrator.
  open    neither. The web interface needs no password. Scripts and MCP still need the API token made on the Settings page.

In the single-user modes (shared and open) there are no accounts: the one caller is an administrator, nothing records who queued a run, and the
REST API and MCP take one API token (`rma_...`) in `Authorization: Bearer`. In multi mode a request is authenticated by a browser session cookie or a
personal API token (`rmu_...`). `RIGMETRIC_AUTH=off` turns authentication off for development and tests.
"""
import asyncio
import hashlib
import hmac
import os
import secrets
import time
from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import HTTPException, Request

from .config import Get_Setting

ROLES = {'viewer': 1, 'operator': 2, 'admin': 3}
DEFAULT_USER_ID = '00000000-0000-0000-0000-0000000000d1'   # owns everything in the single-user modes; first-time setup claims it when accounts are turned on
LOCKED_PASSWORD = '!'   # no password hash is ever equal to this, so nobody can sign in as an account that has it
SESSION_COOKIE = 'rigmetric_session'
SESSION_HOURS = 12
TOKEN_PREFIX = 'rmu_'
ACCESS_PREFIX = 'rma_'   # the one API token of the single-user modes
MIN_PASSWORD = 12
CSRF_HEADER = 'x-rigmetric-client'

current_principal: ContextVar = ContextVar('current_principal', default=None)


def Get_TokenHash(token):
    """SHA-256 of a high-entropy random token (host tokens, session cookies, API tokens). Passwords use Hash_Password instead."""
    return hashlib.sha256(token.encode()).hexdigest()


def Hash_Password(password):
    """scrypt with a random salt, from the standard library: scrypt$N$r$p$salt$hash."""
    salt = os.urandom(16)
    n, r, p = 2 ** 15, 8, 1
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=32)
    return f'scrypt${n}${r}${p}${salt.hex()}${digest.hex()}'


def Test_Password(password, stored):
    try:
        scheme, n, r, p, salt, digest = stored.split('$')
        if scheme != 'scrypt':
            return False
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), maxmem=64 * 1024 * 1024, dklen=32)
        return hmac.compare_digest(got.hex(), digest)
    except Exception:
        return False


def Check_PasswordRules(password, username=''):
    """Returns a problem description, or None when the password is acceptable."""
    if len(password) < MIN_PASSWORD:
        return f'the password must be at least {MIN_PASSWORD} characters'
    if username and password.lower() == username.lower():
        return 'the password must not be the username'
    return None


@dataclass
class Principal:
    username: str
    role: str
    user_id: str | None = None
    via: str = 'session'   # session, token, browser (open mode) or open (authentication off)
    display_name: str = ''
    must_change_password: bool = False
    scope: str = 'system'      # 'user' (a token limited to what its owner created) or 'system'
    token_name: str | None = None
    channel: str = 'web'       # web, api or mcp: where the request came from

    def Allows(self, role):
        rank = ROLES[self.role]
        if self.scope == 'user':
            rank = min(rank, ROLES['operator'])   # a limited token never administers anything
        return rank >= ROLES[role]


def Check_Owner(principal, owner_id):
    """A token limited to its owner's items may change only what that user created."""
    if principal.scope == 'user' and (owner_id is None or str(owner_id) != str(principal.user_id)):
        raise HTTPException(403, 'this token is limited to items created by its owner')


def Auth_Disabled():
    return Get_Setting('RIGMETRIC_AUTH', 'on').lower() == 'off'


def Is_On(name):
    return (Get_Setting(name, 'false') or '').strip().lower() in ('1', 'true', 'yes', 'on')


def Get_AuthMode():
    """'off' (development switch), 'multi', 'shared' or 'open'. Multi-user is opt in; without it a shared access password is opt in too."""
    if Auth_Disabled():
        return 'off'
    if Is_On('RIGMETRIC_MULTI_USER'):
        return 'multi'
    return 'shared' if Is_On('RIGMETRIC_SHARED_SECRET') else 'open'


def Multi_User():
    """Accounts exist: multi mode, or the development switch with RIGMETRIC_MULTI_USER on (which is how the test suite runs)."""
    return Get_AuthMode() == 'multi' or (Auth_Disabled() and Is_On('RIGMETRIC_MULTI_USER'))


def Get_AccessPassword():
    """The shared access password, from RIGMETRIC_ACCESS_PASSWORD or the file named by RIGMETRIC_ACCESS_PASSWORD_FILE."""
    value = Get_Setting('RIGMETRIC_ACCESS_PASSWORD') or ''
    path = Get_Setting('RIGMETRIC_ACCESS_PASSWORD_FILE')
    if not value and path:
        value = open(path, encoding='utf-8').read().strip()
    return value


def Check_AuthConfig():
    """Refuse to start with a shared secret that is missing or weak, rather than starting open."""
    if Get_AuthMode() == 'shared':
        problem = Check_PasswordRules(Get_AccessPassword())
        if problem:
            raise RuntimeError(f'RIGMETRIC_SHARED_SECRET is on but the access password is not usable: {problem} (set RIGMETRIC_ACCESS_PASSWORD or RIGMETRIC_ACCESS_PASSWORD_FILE)')


def Test_AccessPassword(given):
    expected = Get_AccessPassword()
    if not expected:
        return False
    return hmac.compare_digest(hashlib.sha256(given.encode()).digest(), hashlib.sha256(expected.encode()).digest())


def Created_By_Id(principal):
    """The user a plan, job or schedule is recorded against: the signed-in user, or the default user in the single-user modes. Names live on the user, so they can change."""
    return principal.user_id


async def Ensure_DefaultUser(pool):
    """The default user exists from the start, locked, so runs always have an owner and turning accounts on later has an account to claim."""
    async with pool.connection() as conn:
        if await (await conn.execute('SELECT 1 FROM users WHERE id = %s', (DEFAULT_USER_ID,))).fetchone() is None:
            taken = await (await conn.execute("SELECT 1 FROM users WHERE lower(username) = 'default'")).fetchone()
            await conn.execute("INSERT INTO users (id, username, display_name, password_hash, role, disabled, must_change_password) VALUES (%s, %s, 'Default', %s, 'viewer', true, false)",
                               (DEFAULT_USER_ID, 'default-owner' if taken else 'default', LOCKED_PASSWORD))
            await conn.commit()


def From_Browser(request):
    """Open mode trusts the web interface. A browser says so with Sec-Fetch-Site (same origin, or typed in) or with the X-RigMetric-Client header, neither of
    which a page on another site can forge. A script can send either, so this keeps other sites out; it is not a lock against someone who can reach the server."""
    return request.headers.get('sec-fetch-site', '') in ('same-origin', 'none') or bool(request.headers.get(CSRF_HEADER))


def Get_ClientIp(request):
    return request.client.host if request.client else ''


async def Find_SingleUser(request: Request, mode, bearer, api_only):
    """Shared and open modes: the API token, then (not for MCP) the shared-password session or, in open mode, the web interface itself."""
    pool = request.app.state.pool
    if bearer.startswith(ACCESS_PREFIX):
        async with pool.connection() as conn:
            row = await (await conn.execute('SELECT id, name FROM access_tokens WHERE token_hash = %s AND revoked_at IS NULL', (Get_TokenHash(bearer),))).fetchone()
            if row:
                await conn.execute("UPDATE access_tokens SET last_used = now() WHERE id = %s AND (last_used IS NULL OR last_used < now() - interval '1 minute')", (row['id'],))
                await conn.commit()
                return Principal('default', 'admin', DEFAULT_USER_ID, 'token', 'Default', token_name=row['name'], channel='api')
    if api_only:
        return None
    if mode == 'open':
        return Principal('default', 'admin', DEFAULT_USER_ID, 'browser', 'Default') if From_Browser(request) else None
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        async with pool.connection() as conn:
            row = await (await conn.execute('SELECT 1 FROM access_sessions WHERE token_hash = %s AND expires_at > now()', (Get_TokenHash(cookie),))).fetchone()
            if row:
                await conn.execute("UPDATE access_sessions SET last_used = now(), expires_at = now() + make_interval(hours => %s) WHERE token_hash = %s AND last_used < now() - interval '1 minute'",
                                   (SESSION_HOURS, Get_TokenHash(cookie)))
                await conn.commit()
                return Principal('default', 'admin', DEFAULT_USER_ID, 'session', 'Default')
    return None


async def Find_Principal(request: Request, api_only=False):
    """Resolve the caller, or None. Does not raise. api_only is for MCP: only a token counts, never a cookie or the web interface."""
    mode = Get_AuthMode()
    if mode == 'off':
        return Principal('anonymous', 'admin', None, 'open')
    pool = request.app.state.pool
    header = request.headers.get('authorization', '')
    bearer = header[7:] if header.lower().startswith('bearer ') else request.query_params.get('token', '')
    if mode != 'multi':
        return await Find_SingleUser(request, mode, bearer, api_only)
    if bearer.startswith(TOKEN_PREFIX):
        async with pool.connection() as conn:
            row = await (await conn.execute(
                """SELECT t.id AS token_id, t.name AS token_name, t.scope, u.id, u.username, u.display_name, u.role, u.must_change_password
                   FROM api_tokens t JOIN users u ON u.id = t.user_id
                   WHERE t.token_hash = %s AND t.revoked_at IS NULL AND (t.expires_at IS NULL OR t.expires_at > now()) AND NOT u.disabled""",
                (Get_TokenHash(bearer),))).fetchone()
            if row:
                await conn.execute("UPDATE api_tokens SET last_used = now() WHERE id = %s AND (last_used IS NULL OR last_used < now() - interval '1 minute')", (row['token_id'],))
                await conn.commit()
                return Principal(row['username'], row['role'], str(row['id']), 'token', row['display_name'], row['must_change_password'],
                                 scope=row['scope'], token_name=row['token_name'], channel='api')
    cookie = request.cookies.get(SESSION_COOKIE) if not api_only else None
    if cookie:
        async with pool.connection() as conn:
            row = await (await conn.execute(
                """SELECT u.id, u.username, u.display_name, u.role, u.must_change_password
                   FROM sessions s JOIN users u ON u.id = s.user_id
                   WHERE s.token_hash = %s AND s.expires_at > now() AND NOT u.disabled""", (Get_TokenHash(cookie),))).fetchone()
            if row:
                await conn.execute("UPDATE sessions SET last_used = now(), expires_at = now() + make_interval(hours => %s) WHERE token_hash = %s AND last_used < now() - interval '1 minute'",
                                   (SESSION_HOURS, Get_TokenHash(cookie)))
                await conn.commit()
                return Principal(row['username'], row['role'], str(row['id']), 'session', row['display_name'], row['must_change_password'])
    return None


async def Require_Auth(request: Request):
    """Dependency: any signed-in caller. Browsers must send the X-RigMetric-Client header on changes, which a cross-site form cannot (CSRF)."""
    principal = await Find_Principal(request)
    if principal is None:
        raise HTTPException(401, 'sign in required')
    if principal.via in ('session', 'browser') and request.method not in ('GET', 'HEAD', 'OPTIONS') and not request.headers.get(CSRF_HEADER):
        raise HTTPException(403, 'missing X-RigMetric-Client header')
    if principal.must_change_password and not request.url.path.startswith('/api/auth/'):
        raise HTTPException(403, 'change your password first')
    request.state.principal = principal
    current_principal.set(principal)
    if principal.channel == 'api':
        await Note_ApiUse(request, principal)
    return principal


API_USE_LOG_SECONDS = 600   # a token that keeps polling is noted once per 10 minutes, not on every request
api_use_logged = {}


async def Note_ApiUse(request: Request, principal):
    """Audit that a token was used for the REST API: the first request, then at most one entry per token every 10 minutes. Changes are audited one by one anyway."""
    key = (principal.username, principal.token_name)
    now = time.monotonic()
    if now - api_use_logged.get(key, -1e12) < API_USE_LOG_SECONDS:
        return
    api_use_logged[key] = now
    async with request.app.state.pool.connection() as conn:
        await Write_Audit(conn, principal, 'api.used', request.url.path, {'method': request.method}, Get_ClientIp(request))
        await conn.commit()


async def Require_Multi(request: Request):
    """Dependency for account management, which exists only in multi-user mode."""
    if not Multi_User():
        raise HTTPException(404, 'multi-user mode is off on this server')


def Require_Role(role):
    async def check(request: Request):
        principal = await Require_Auth(request)
        if not principal.Allows(role):
            raise HTTPException(403, f'this needs the {role} role')
        return principal
    return check


async def Write_Audit(conn, principal, action, target=None, detail=None, ip=None):
    from psycopg.types.json import Jsonb
    await conn.execute('INSERT INTO audit_log (user_id, username, action, target, detail, ip, channel, token_name) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)',
                       (principal.user_id if principal and principal.user_id else None, principal.username if principal else 'anonymous', action, target, Jsonb(detail or {}), ip,
                        getattr(principal, 'channel', 'web'), getattr(principal, 'token_name', None)))


class LoginLimiter:
    """Slows password guessing: 5 failures for one username and address within 5 minutes lock further tries for the rest of that window."""
    def __init__(self, limit=5, window=300):
        self.limit, self.window, self.failures = limit, window, {}

    def Check(self, key):
        now = time.monotonic()
        recent = [t for t in self.failures.get(key, []) if now - t < self.window]
        self.failures[key] = recent
        return len(recent) < self.limit

    def Fail(self, key):
        self.failures.setdefault(key, []).append(time.monotonic())

    def Clear(self, key):
        self.failures.pop(key, None)


limiter = LoginLimiter()


async def Burn_PasswordTime(password):
    """Spend about the same time as a real check when the user does not exist, so response time does not reveal which usernames exist."""
    await asyncio.to_thread(Test_Password, password, 'scrypt$32768$8$1$' + '00' * 16 + '$' + '00' * 32)


def Make_Token(prefix=''):
    return prefix + secrets.token_urlsafe(32)
