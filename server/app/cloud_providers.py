"""Cloud settings, never credentials. All paid requests are executed by a cloud agent."""
import datetime
import re
from decimal import Decimal
from typing import Literal
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from psycopg.types.json import Jsonb

from .auth import Get_AuthMode, Get_ClientIp, Require_Role, Write_Audit
from .events import Dump_Json

router = APIRouter(prefix='/api/cloud-providers', dependencies=[Depends(Require_Role('admin'))])
ACCESS_MESSAGE = 'Cloud providers require multi-user or shared-password mode. Set RIGMETRIC_SHARED_SECRET=true and RIGMETRIC_ACCESS_PASSWORD (at least 12 characters), or RIGMETRIC_MULTI_USER=true. Development mode also disables cloud providers.'
KINDS = ('openai', 'openai-responses', 'anthropic', 'azure-openai')


def Require_CloudAccess():
    if Get_AuthMode() not in ('multi', 'shared'):
        raise HTTPException(403, ACCESS_MESSAGE)


class CloudModel(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    id: UUID | None = None
    model: str = Field(min_length=1, max_length=200)
    label: str = Field(min_length=1, max_length=200)
    input_price: Decimal | None = Field(default=None, ge=0, max_digits=24, decimal_places=12)
    output_price: Decimal | None = Field(default=None, ge=0, max_digits=24, decimal_places=12)
    cached_input_price: Decimal | None = Field(default=None, ge=0, max_digits=24, decimal_places=12)
    price_date: datetime.date | None = None


class CloudProvider(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    kind: Literal['openai', 'openai-responses', 'anthropic', 'azure-openai']
    base_url: str = Field(max_length=2000)
    extra_headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    request_concurrency: int = Field(default=1, ge=1, le=32)
    budget_enabled: bool = False
    job_cap_usd: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=12)
    monthly_cap_usd: Decimal | None = Field(default=None, gt=0, max_digits=24, decimal_places=12)
    models: list[CloudModel] = Field(default_factory=list, max_length=200)

    @field_validator('extra_headers')
    @classmethod
    def Check_Headers(cls, headers):
        # An allowlist prevents accidentally persisting credentials in otherwise arbitrary headers.
        allowed = {'http-referer', 'x-title', 'openai-organization', 'openai-project', 'anthropic-version', 'anthropic-beta'}
        if len(headers) > 10 or any(k.lower() not in allowed or not re.fullmatch(r'[A-Za-z0-9-]+', k) or len(v) > 500 or any(ord(c) < 32 or ord(c) > 126 for c in v) for k, v in headers.items()):
            raise ValueError('extra headers may only contain non-secret provider metadata: ' + ', '.join(sorted(allowed)))
        return headers

    @model_validator(mode='after')
    def Check_Provider(self):
        url = urlsplit(self.base_url)
        if url.scheme not in ('https', 'http') or not url.hostname or url.username or url.password or url.fragment or any(ord(c) < 33 for c in self.base_url):
            raise ValueError('base URL must be HTTP or HTTPS without credentials or a fragment')
        query = parse_qs(url.query)
        if any(k != 'api-version' for k in query) or (url.query and not query):
            raise ValueError('only the non-secret api-version query is allowed in a base URL')
        if self.kind == 'azure-openai' and (not query.get('api-version') or '/deployments/' not in url.path):
            raise ValueError('Azure needs a deployment URL and an api-version query')
        if self.kind != 'azure-openai' and url.query:
            raise ValueError('a query is only supported for Azure api-version')
        if len({m.model for m in self.models}) != len(self.models):
            raise ValueError('model ids must be unique within a provider')
        return self


async def Find_Provider(conn, provider_id, lock=False):
    row = await (await conn.execute('SELECT * FROM cloud_providers WHERE id = %s' + (' FOR UPDATE' if lock else ''), (provider_id,))).fetchone()
    if row is None:
        raise HTTPException(404, 'cloud provider not found')
    return row


async def List_Providers(conn):
    rows = await (await conn.execute('SELECT * FROM cloud_providers ORDER BY created_at, id')).fetchall()
    for row in rows:
        row['has_key'] = bool(Get_ProviderKey(row['id']))
        from .cloud_budgets import Get_MonthSpend
        month = await Get_MonthSpend(conn, row['id'])
        row['monthly_spend_usd'], row['reserved_usd'] = month['spent'], month['reserved']
        row['monthly_spend_unknown'] = bool(month['unknown'])
        row['models'] = await (await conn.execute('SELECT * FROM cloud_models WHERE provider_id = %s ORDER BY label, id', (row['id'],))).fetchall()
    return rows


async def Save_Provider(conn, body, provider_id=None):
    fields = body.model_dump(exclude={'models'})
    fields['extra_headers'] = Jsonb(fields['extra_headers'])
    if provider_id is None:
        if any(m.id for m in body.models):
            raise HTTPException(422, 'new models must not supply an internal id')
        row = await (await conn.execute('INSERT INTO cloud_providers (' + ', '.join(fields) + ') VALUES (' + ', '.join(['%s'] * len(fields)) + ') RETURNING *', tuple(fields.values()))).fetchone()
    else:
        await Find_Provider(conn, provider_id, lock=True)
        row = await (await conn.execute('UPDATE cloud_providers SET ' + ', '.join(f'{k} = %s' for k in fields) + ' WHERE id = %s RETURNING *', (*fields.values(), provider_id))).fetchone()
        existing = {str(m['id']): m for m in await (await conn.execute('SELECT * FROM cloud_models WHERE provider_id = %s', (provider_id,))).fetchall()}
        if set(existing) - {str(m.id) for m in body.models if m.id}:
            raise HTTPException(422, 'keep existing models to preserve spend history; disable the provider to stop using it')
        for m in body.models:
            if m.id and (str(m.id) not in existing or existing[str(m.id)]['model'] != m.model):
                raise HTTPException(422, 'an existing model id cannot be moved or changed; add a new model instead')
    for m in body.models:
        values = m.model_dump(exclude={'id'})
        if m.id:
            await conn.execute('UPDATE cloud_models SET ' + ', '.join(f'{k} = %s' for k in values) + ' WHERE id = %s AND provider_id = %s', (*values.values(), m.id, row['id']))
        else:
            await conn.execute('INSERT INTO cloud_models (provider_id, ' + ', '.join(values) + ') VALUES (' + ', '.join(['%s'] * (len(values) + 1)) + ')', (row['id'], *values.values()))
    return row


@router.get('')
async def Get_Providers(request: Request):
    async with request.app.state.pool.connection() as conn:
        rows = await List_Providers(conn)
    from fastapi.responses import Response
    return Response(Dump_Json({'available': Get_AuthMode() in ('multi', 'shared'), 'message': ACCESS_MESSAGE, 'providers': rows}), media_type='application/json')


@router.post('', status_code=201, dependencies=[Depends(Require_CloudAccess)])
async def Add_Provider(request: Request, body: CloudProvider):
    async with request.app.state.pool.connection() as conn:
        row = await Save_Provider(conn, body)
        await Write_Audit(conn, request.state.principal, 'cloud_provider.created', str(row['id']), {}, Get_ClientIp(request))
        await conn.commit()
    await Push_Providers(request.app)
    return {'id': str(row['id'])}


@router.put('/{provider_id}', dependencies=[Depends(Require_CloudAccess)])
async def Update_Provider(request: Request, provider_id: UUID, body: CloudProvider):
    async with request.app.state.pool.connection() as conn:
        await Save_Provider(conn, body, provider_id)
        await Write_Audit(conn, request.state.principal, 'cloud_provider.updated', str(provider_id), {}, Get_ClientIp(request))
        await conn.commit()
    await Push_Providers(request.app)
    return {'id': str(provider_id)}


def Provider_KeyName(provider_id):
    return 'provider-' + str(provider_id)


def Get_ProviderKey(provider_id):
    from .engine_keys import Get_Keys
    return Get_Keys('cloud').get(Provider_KeyName(provider_id), '')


async def Push_Providers(app):
    """Deliver a full configuration only to cloud hosts; credentials use the existing key message."""
    from .engine_keys import Get_Keys
    async with app.state.pool.connection() as conn:
        hosts = await (await conn.execute("SELECT id FROM hosts WHERE profile->>'cloud' = 'true'")).fetchall()
        engines = await Get_CloudEngines(conn) if Get_AuthMode() in ('multi', 'shared') else []
    for host in hosts:
        await app.state.agents.Send(host['id'], {'type': 'engine.config', 'engines': engines})
        keys = Get_Keys(host['id'])
        for e in engines:
            key = Get_ProviderKey(e['provider_id'])
            if key and e['runnable']:
                keys[e['name']] = key
        await app.state.agents.Send(host['id'], {'type': 'engine.keys', 'keys': keys})
    from .cloud_budgets import Enforce_RunningBudgets
    async with app.state.pool.connection() as conn:
        await Enforce_RunningBudgets(app, conn)
        await conn.commit()


async def Get_CloudEngines(conn):
    engines = []
    for p in await List_Providers(conn):
        for m in p['models']:
            engines.append({'name': 'cloud-' + str(m['id']), 'engine': p['name'], 'kind': p['kind'], 'base_url': p['base_url'],
                            'provider_id': str(p['id']), 'model_id': str(m['id']), 'model': m['model'], 'family': m['label'], 'gpu_mode': 'cloud',
                            'extra_headers': p['extra_headers'], 'request_concurrency': p['request_concurrency'],
                            'prices': {k: str(m[k]) if m[k] is not None else None for k in ('input_price', 'output_price', 'cached_input_price', 'price_date')},
                            'budget_enabled': p['budget_enabled'], 'job_cap_usd': str(p['job_cap_usd']) if p['job_cap_usd'] else None,
                            'monthly_cap_usd': str(p['monthly_cap_usd']) if p['monthly_cap_usd'] else None,
                            'monthly_remaining_usd': str(max(Decimal(0), p['monthly_cap_usd'] - p['monthly_spend_usd'] - p['reserved_usd'])) if p['budget_enabled'] and p['monthly_cap_usd'] else None,
                            'runnable': p['enabled'] and bool(Get_ProviderKey(p['id'])), 'models': [m['model']],
                            'request_timeout_seconds': 600})
    return engines


@router.put('/{provider_id}/key', dependencies=[Depends(Require_CloudAccess)])
async def Set_ProviderKey(request: Request, provider_id: UUID, body: dict):
    from .engine_keys import MAX_KEY, Save_Key
    key = body.get('key')
    if not isinstance(key, str) or not key.strip() or len(key) > MAX_KEY or any(ord(c) < 33 or ord(c) > 126 for c in key.strip()):
        raise HTTPException(422, 'a key of up to 4096 printable characters on one line is required')
    async with request.app.state.pool.connection() as conn:
        await Find_Provider(conn, provider_id)
        Save_Key('cloud', Provider_KeyName(provider_id), key.strip())
        await Write_Audit(conn, request.state.principal, 'cloud_key.set', str(provider_id), {}, Get_ClientIp(request))
        await conn.commit()
    await Push_Providers(request.app)
    return {'has_key': True}


@router.delete('/{provider_id}/key', status_code=204, dependencies=[Depends(Require_CloudAccess)])
async def Delete_ProviderKey(request: Request, provider_id: UUID):
    from .engine_keys import Remove_Key
    async with request.app.state.pool.connection() as conn:
        await Find_Provider(conn, provider_id)
        Remove_Key('cloud', Provider_KeyName(provider_id))
        await Write_Audit(conn, request.state.principal, 'cloud_key.removed', str(provider_id), {}, Get_ClientIp(request))
        await conn.commit()
    await Push_Providers(request.app)


@router.post('/{provider_id}/test', dependencies=[Depends(Require_CloudAccess)])
async def Test_Connection(request: Request, provider_id: UUID):
    """Queue one tiny measured request on an idle cloud agent, never on the server."""
    from .auth import Created_By_Id
    async with request.app.state.pool.connection() as conn:
        provider = await Find_Provider(conn, provider_id)
        if not provider['enabled'] or not Get_ProviderKey(provider_id):
            raise HTTPException(422, 'enable the provider and set its key first')
        model = await (await conn.execute('SELECT id FROM cloud_models WHERE provider_id = %s ORDER BY id LIMIT 1', (provider_id,))).fetchone()
        if not model:
            raise HTTPException(422, 'add a model first')
        hosts = await (await conn.execute("SELECT id FROM hosts h WHERE profile->>'cloud' = 'true' AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.host_id = h.id AND j.status = 'running') ORDER BY name")).fetchall()
        host = next((h for h in hosts if request.app.state.agents.Is_Online(h['id'])), None)
        if host is None:
            raise HTTPException(409, 'no idle cloud agent is connected; start the cloud-agent container first')
        steps = [{'test': 'speed.short', 'params': {'engine': 'cloud-' + str(model['id']), 'prompt_tokens': 8, 'output_tokens': 16, 'warmup': 0, 'runs': 1, '_connection_test': True}}]
        from .cloud_runs import Validate_CloudQueue
        steps, _ = await Validate_CloudQueue(conn, host['id'], steps, confirmed=True)
        job = await (await conn.execute("INSERT INTO jobs (host_id, trigger, steps, created_by_id, cloud_confirmed) VALUES (%s, 'connection-test', %s, %s, true) RETURNING id", (host['id'], Jsonb(steps), Created_By_Id(request.state.principal)))).fetchone()
        await Write_Audit(conn, request.state.principal, 'cloud_provider.tested', str(provider_id), {'job_id': str(job['id'])}, Get_ClientIp(request))
        await conn.commit()
    return {'job_id': str(job['id'])}


@router.get('/{provider_id}/test/{job_id}')
async def Get_ConnectionTest(request: Request, provider_id: UUID, job_id: UUID):
    async with request.app.state.pool.connection() as conn:
        await Find_Provider(conn, provider_id)
        job = await (await conn.execute("SELECT status, reason FROM jobs WHERE id = %s AND trigger = 'connection-test' AND steps->0->'params'->>'engine' IN (SELECT 'cloud-' || id::text FROM cloud_models WHERE provider_id = %s)", (job_id, provider_id))).fetchone()
        if job is None:
            raise HTTPException(404, 'connection test not found')
        sample = await (await conn.execute("SELECT s.ok, s.latency_ms, s.extra FROM samples s JOIN runs r ON r.id = s.run_id WHERE r.job_id = %s ORDER BY s.id DESC LIMIT 1", (job_id,))).fetchone()
    return {'status': job['status'], 'success': bool(sample and sample['ok']), 'status_code': (sample['extra'] or {}).get('status_code') if sample else None,
            'latency_ms': sample['latency_ms'] if sample else None, 'reason': job['reason']}
