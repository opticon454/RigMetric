"""MCP endpoint for AI command lines, mounted at /mcp (streamable HTTP). Read tools are always on; queueing or cancelling a run needs RIGMETRIC_MCP_ALLOW_WRITE=1."""
import json
import os
from contextvars import ContextVar

import httpx
from fastapi import HTTPException
from mcp.server.mcpserver import MCPServer
from psycopg.types.json import Jsonb

from . import queries
from .reference_checks import Finish_Reference
from .auth import Check_Owner, Created_By_Id, Find_Principal, Get_AuthMode, current_principal, Write_Audit
from .events import Dump_Json, Send_Event
from .telemetry import Get_TelemetrySummary
from .stats import Get_RunStats
from .testcatalog import CATALOG, Test_Plan

INSTRUCTIONS = ('RigMetric results database for local LLM benchmarks. Start with get_filter_options to see valid filter values, then list_runs. '
                'Speeds are tokens per second. Quality is a percent and is ranked within one machine. Models with no quality run are listed as unscored, not as zero. '
                'prompt_tokens is the measured prompt length; context is only the capacity the server reserved.')

auth_header = ContextVar('mcp_auth_header', default='')
WRITE_OFF = {'error': 'changes from MCP are disabled on this server (RIGMETRIC_MCP_ALLOW_WRITE is not 1)'}


def Plain(data):
    return json.loads(Dump_Json(data))


def Build_Mcp(app):
    mcp = MCPServer('RigMetric', instructions=INSTRUCTIONS)

    def pool():
        return app.state.pool

    @mcp.tool()
    async def get_filter_options() -> dict:
        """Valid values for every filter (kind, engine, family, quantisation, gpu_mode, host, status, tag, model_family)."""
        async with pool().connection() as conn:
            return Plain(await queries.Get_FilterOptions(conn))

    @mcp.tool()
    async def list_runs(kind: str = '', engine: str = '', family: str = '', quantisation: str = '', gpu_mode: str = '', host: str = '', status: str = '',
                        tag: str = '', q: str = '', since_days: int = 0, prompt_min: int = 0, prompt_max: int = 0, model_family: str = '', shared: str = '',
                        sort: str = 'finished_at', direction: str = 'desc', limit: int = 50, offset: int = 0) -> dict:
        """Filtered list of runs (comma-separate several values per filter). Returns total and rows with median speeds in summary.medians."""
        params = {k: str(v) for k, v in dict(kind=kind, engine=engine, family=family, quantisation=quantisation, gpu_mode=gpu_mode, host=host, status=status,
                                              tag=tag, q=q, since_days=since_days or '', prompt_min=prompt_min or '', prompt_max=prompt_max or '', model_family=model_family, shared=shared, sort=sort, dir=direction).items() if v != ''}
        async with pool().connection() as conn:
            total, rows = await queries.Get_Runs(conn, params, min(limit, 200), offset)
        return Plain({'total': total, 'runs': rows})

    @mcp.tool()
    async def get_run(run_id: str) -> dict:
        """One run in full: settings, hardware, the statistics table (avg, min, max, p99, p90, p50, std per metric), quality scores with their extra
        (errors, truncated and unreadable replies, interval, method_id) and outages. The run's summary.validity says whether it counts."""
        async with pool().connection() as conn:
            run = await (await conn.execute('SELECT * FROM runs WHERE id = %s', (run_id,))).fetchone()
            if run is None:
                return {'error': 'run not found'}
            run.pop('raw', None)
            run['telemetry_summary'] = await Get_TelemetrySummary(conn, run_id)
            samples = await (await conn.execute('SELECT * FROM samples WHERE run_id = %s', (run_id,))).fetchall()
            scores = await (await conn.execute("SELECT set_name, correct, total, percent, extra->'truncated' AS truncated, extra->'unreadable' AS unreadable, extra FROM quality_scores WHERE run_id = %s", (run_id,))).fetchall()
            outages = await (await conn.execute('SELECT started_at, ended_at, cycles FROM outages WHERE run_id = %s', (run_id,))).fetchall()
        return Plain({'run': run, 'stats': Get_RunStats(samples), 'quality': scores, 'outages': outages, 'sample_count': len(samples)})

    @mcp.tool()
    async def compare_runs(run_ids: list[str], host: str = '') -> dict:
        """Scores for up to ten runs, with quality verdicts grouped by machine. Pass a host name or ID for one machine's verdicts."""
        data = await api('GET', '/compare', {'ids': ','.join(run_ids[:10]), 'host': host})
        for item in data.get('runs', []):
            item['run'].pop('settings', None)
            item['run'].pop('hardware', None)
        return data

    @mcp.tool()
    async def get_standings(set_name: str, thinking: str = 'off', host: str = '') -> dict:
        """Every model's latest ranked result on a quality set. Pass a host name or ID, or get separate standings for each machine."""
        return await api('GET', '/standings', {'set': set_name, 'thinking': thinking, 'host': host})

    @mcp.tool()
    async def get_tradeoff(host: str = '', gpu_mode: str = '', engine: str = '', bucket: str = '', since_days: int = 0, include_shared: str = '') -> dict:
        """Quality and speed for the same machine, with its frontier and cards. Without a host name or ID, returns one group per machine."""
        return await api('GET', '/dashboards/tradeoff', {
            'host': host, 'gpu_mode': gpu_mode, 'engine': engine, 'bucket': bucket,
            'since_days': since_days or None, 'include_shared': include_shared,
        })

    @mcp.tool()
    async def list_hosts() -> list:
        """Hosts with online state, hardware inventory, maintenance flag and the job currently running."""
        async with pool().connection() as conn:
            rows = await (await conn.execute(
                """SELECT h.id, h.name, h.os, h.arch, h.status, h.last_seen, h.hardware, h.profile - 'power' AS profile, h.reference, h.reference_state,
                          (SELECT id FROM jobs j WHERE j.host_id = h.id AND j.status = 'running' LIMIT 1) AS running_job FROM hosts h ORDER BY h.name""")).fetchall()
        for r in rows:
            r['online'] = app.state.agents.Is_Online(r['id'])
        return Plain(rows)

    @mcp.tool()
    async def list_jobs(status: str = '', limit: int = 30) -> list:
        """Recent jobs (queued, running, done, failed, cancelled, skipped, missed, interrupted) with the reason a job is waiting."""
        where, values = ['TRUE'], []
        if status:
            where.append('j.status = ANY(%s)')
            values.append(status.split(','))
        async with pool().connection() as conn:
            rows = await (await conn.execute(
                f"""SELECT j.id, h.name AS host, j.status, j.reason, j.trigger, j.progress, j.queued_at, j.started_at, j.finished_at, jsonb_array_length(j.steps) AS steps
                    FROM jobs j JOIN hosts h ON h.id = j.host_id WHERE {' AND '.join(where)} ORDER BY j.queued_at DESC LIMIT %s""", values + [min(limit, 200)])).fetchall()
        return Plain(rows)

    @mcp.tool()
    async def list_tests() -> list:
        """The tests a plan can contain, with default parameters."""
        return CATALOG

    @mcp.tool()
    async def get_recommendations(include_shared: str = '', host: str = '') -> dict:
        """Per-task recommendations and leaders. Specify a host name or ID, or receive one result group per machine."""
        return await api('GET', '/dashboards/recommendations', {'host': host, 'include_shared': include_shared})

    @mcp.tool()
    async def get_stability(days: int = 90) -> dict:
        """Outages (with power cycles) and interrupted, failed or missed jobs over the last N days."""
        async with pool().connection() as conn:
            outages = await (await conn.execute(
                """SELECT h.name AS host, o.started_at, o.ended_at, o.cycles, o.run_id FROM outages o JOIN hosts h ON h.id = o.host_id
                   WHERE o.started_at >= now() - make_interval(days => %s) ORDER BY o.started_at DESC""", (days,))).fetchall()
            jobs = await (await conn.execute(
                """SELECT h.name AS host, j.status, j.reason, j.queued_at FROM jobs j JOIN hosts h ON h.id = j.host_id
                   WHERE j.status IN ('interrupted', 'failed', 'missed') AND j.queued_at >= now() - make_interval(days => %s) ORDER BY j.queued_at DESC LIMIT 100""", (days,))).fetchall()
        return Plain({'outages': outages, 'jobs': jobs})

    @mcp.tool()
    async def queue_run(host: str, tests: list[str] | None = None, engine: str = '', model: str = '', steps: list[dict] | None = None, cloud_confirmed: bool = False) -> dict:
        """Queue tests on a host with an explicit engine/model. Supply test IDs or full steps with per-test params, not both. Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        if os.environ.get('RIGMETRIC_MCP_ALLOW_WRITE') != '1':
            return {'error': 'queueing from MCP is disabled on this server (RIGMETRIC_MCP_ALLOW_WRITE is not 1)'}
        if tests is not None and steps is not None:
            return {'error': 'supply tests or steps, not both'}
        steps = steps if steps is not None else [{'test': t} for t in (tests or [])]
        problems = Test_Plan(steps)
        if problems:
            return {'error': problems}
        overrides = {k: v for k, v in {'engine': engine, 'model': model}.items() if v}
        steps = [{**s, 'params': {**s.get('params', {}), **overrides}} for s in steps]
        async with pool().connection() as conn:
            h = await (await conn.execute('SELECT id FROM hosts WHERE name = %s', (host,))).fetchone()
            if h is None:
                return {'error': f'unknown host {host!r}'}
            from .cloud_runs import Validate_CloudQueue
            steps, estimate = await Validate_CloudQueue(conn, h['id'], steps, confirmed=cloud_confirmed)
            who = current_principal.get()
            row = await (await conn.execute("INSERT INTO jobs (host_id, trigger, steps, created_by_id, cloud_confirmed) VALUES (%s, 'mcp', %s, %s, %s) RETURNING id", (h['id'], Jsonb(steps), Created_By_Id(who) if who else None, estimate['cloud']))).fetchone()
            await Send_Event(conn, 'job.queued', host_id=h['id'], payload={'job_id': row['id'], 'via': 'mcp', 'by': Created_By_Id(who) if who else None})
            if who:
                await Write_Audit(conn, who, 'job.queued', str(row['id']), {'via': 'mcp', 'host': host, 'engine': engine, 'model': model})
            await conn.commit()
        return Plain({'job_id': row['id'], 'status': 'queued'})

    @mcp.tool()
    async def cancel_job(job_id: str) -> dict:
        """Cancel a queued job, or ask the agent to stop a running one. Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        if os.environ.get('RIGMETRIC_MCP_ALLOW_WRITE') != '1':
            return {'error': 'cancelling from MCP is disabled on this server (RIGMETRIC_MCP_ALLOW_WRITE is not 1)'}
        async with pool().connection() as conn:
            try:
                await conn.execute('SELECT id FROM hosts WHERE id = (SELECT host_id FROM jobs WHERE id = %s) FOR NO KEY UPDATE', (job_id,))
                job = await (await conn.execute('SELECT id, host_id, status, created_by_id FROM jobs WHERE id = %s', (job_id,))).fetchone()
            except Exception:   # a malformed id is not a uuid
                return {'error': 'job not found'}
            if job is None:
                return {'error': 'job not found'}
            try:
                if current_principal.get():
                    Check_Owner(current_principal.get(), job['created_by_id'])
            except HTTPException as limit:
                return {'error': limit.detail}
            if job['status'] == 'queued':
                await conn.execute("UPDATE jobs SET status = 'cancelled', finished_at = now(), reason = 'cancelled before it started' WHERE id = %s", (job_id,))
                await Finish_Reference(conn, job['host_id'], job_id, 'cancelled')
                await Send_Event(conn, 'job.finished', host_id=job['host_id'], payload={'job_id': job_id, 'status': 'cancelled'})
            elif job['status'] == 'running':
                await conn.execute('UPDATE jobs SET cancel_requested = true WHERE id = %s', (job_id,))
                await app.state.agents.Send(job['host_id'], {'type': 'job.cancel', 'job_id': job_id})
            else:
                return {'error': f"job is already {job['status']}"}
            who = current_principal.get()
            if who:
                await Write_Audit(conn, who, 'job.cancelled', job_id, {'via': 'mcp'})
            await conn.commit()
        return {'ok': True, 'was': job['status']}

    async def api(method, path, params=None, body=None, write=False):
        """Call the REST API in process as the same caller, so its validation and role checks apply unchanged."""
        if write and os.environ.get('RIGMETRIC_MCP_ALLOW_WRITE') != '1':
            return WRITE_OFF
        headers = {'authorization': auth_header.get()} if auth_header.get() else {}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://mcp.internal', headers=headers) as c:
            r = await c.request(method, '/api' + path, params={k: v for k, v in (params or {}).items() if v not in ('', None)}, json=body)
        if r.status_code >= 400:
            try:
                detail = r.json().get('detail', r.text)
            except Exception:
                detail = r.text
            return {'error': detail, 'status': r.status_code}
        if r.headers.get('content-type', '').startswith('application/json'):
            return r.json()
        return {'ok': True, 'content': r.text} if r.text else {'ok': True}

    @mcp.tool()
    async def estimate_cloud_run(host_id: str, steps: list[dict]) -> dict:
        """Review paid cloud request and cost estimates before queue_run with cloud_confirmed=true. Prices are public settings; no keys are returned."""
        return await api('POST', '/cloud-estimate', body={'host_id': host_id, 'steps': steps})

    @mcp.tool()
    async def get_run_telemetry(run_id: str, max_points: int = 600) -> dict:
        """Power, temperature and clock telemetry recorded during a run."""
        return await api('GET', f'/runs/{run_id}/telemetry', {'max_points': max_points})

    @mcp.tool()
    async def get_context_scaling(family: str, quantisation: str = '', include_shared: bool = False) -> dict:
        """Speed against prompt length for a model family."""
        return await api('GET', '/dashboards/context-scaling', {'family': family, 'quantisation': quantisation, 'include_shared': str(include_shared).lower()})

    @mcp.tool()
    async def get_hardware_comparison(family: str, quantisation: str = '', include_shared: bool = False) -> dict:
        """The same model compared across hosts and hardware."""
        return await api('GET', '/dashboards/hardware', {'family': family, 'quantisation': quantisation, 'include_shared': str(include_shared).lower()})

    @mcp.tool()
    async def export_runs(format: str = 'json', kind: str = '', engine: str = '', family: str = '', host: str = '', status: str = '', q: str = '') -> dict:
        """Export up to 5000 runs as json or csv text (same filters as list_runs)."""
        return await api('GET', f'/export/runs.{format}', {'kind': kind, 'engine': engine, 'family': family, 'host': host, 'status': status, 'q': q})

    @mcp.tool()
    async def get_host_results_count(host_id: str) -> dict:
        """How many runs and results belong to a host (what removing it with its results would delete)."""
        return await api('GET', f'/hosts/{host_id}/results-count')

    @mcp.tool()
    async def list_plans() -> list:
        """Saved test plans."""
        return await api('GET', '/plans')

    @mcp.tool()
    async def list_schedules() -> list:
        """Schedules with host, plan and next run time."""
        return await api('GET', '/schedules')

    @mcp.tool()
    async def list_downloads() -> list:
        """Agent installers available from the server."""
        return await api('GET', '/downloads')

    @mcp.tool()
    async def get_recovery_settings() -> dict:
        """Power recovery (Home Assistant) settings, with secrets left out."""
        return await api('GET', '/settings/recovery')

    @mcp.tool()
    async def get_ai_settings() -> dict:
        """The assistant settings, with the API key left out."""
        return await api('GET', '/settings/ai')

    @mcp.tool()
    async def get_recovery_options() -> dict:
        """Home Assistant entities that can be chosen for recovery (admin)."""
        return await api('GET', '/settings/recovery/options')

    @mcp.tool()
    async def get_health() -> dict:
        """Server and database health check."""
        return await api('GET', '/health')

    @mcp.tool()
    async def get_me() -> dict:
        """Who the token belongs to and their role."""
        return await api('GET', '/auth/me')

    @mcp.tool()
    async def list_users() -> list:
        """Accounts and roles (admin, read only)."""
        return await api('GET', '/users')

    @mcp.tool()
    async def get_audit_log(limit: int = 200, username: str = '', action: str = '') -> list:
        """Recent audit entries, newest first (admin, read only)."""
        return await api('GET', '/audit', {'limit': limit, 'username': username, 'action': action})

    @mcp.tool()
    async def list_ai_modes() -> list:
        """The assistant modes this account may use."""
        return await api('GET', '/ai/modes')

    # Changes: each needs RIGMETRIC_MCP_ALLOW_WRITE=1, and the API enforces the role.
    @mcp.tool()
    async def delete_run(run_id: str) -> dict:
        """Delete a run and its samples (operator). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('DELETE', f'/runs/{run_id}', write=True)

    @mcp.tool()
    async def rerun_run(run_id: str, cloud_confirmed: bool = False) -> dict:
        """Queue the same test again from an existing run (operator). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('POST', f'/runs/{run_id}/rerun', body={'cloud_confirmed': cloud_confirmed}, write=True)

    @mcp.tool()
    async def rerun_job(job_id: str, cloud_confirmed: bool = False) -> dict:
        """Queue a copy of an existing job (operator). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('POST', f'/jobs/{job_id}/rerun', body={'cloud_confirmed': cloud_confirmed}, write=True)

    @mcp.tool()
    async def delete_job(job_id: str) -> dict:
        """Remove a finished job from the list; its runs stay (operator). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('DELETE', f'/jobs/{job_id}', write=True)

    @mcp.tool()
    async def create_plan(plan: dict) -> dict:
        """Save a test plan: {name, steps: [{test, params}]} (operator). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('POST', '/plans', body=plan, write=True)

    @mcp.tool()
    async def update_plan(plan_id: str, plan: dict) -> dict:
        """Replace a saved plan (operator). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('PUT', f'/plans/{plan_id}', body=plan, write=True)

    @mcp.tool()
    async def delete_plan(plan_id: str) -> dict:
        """Delete a saved plan (operator). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('DELETE', f'/plans/{plan_id}', write=True)

    @mcp.tool()
    async def create_schedule(schedule: dict) -> dict:
        """Create a schedule: {plan_id, host_id, kind: once|cron, cron, tz, run_at, misfire} (operator). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('POST', '/schedules', body=schedule, write=True)

    @mcp.tool()
    async def set_schedule_enabled(schedule_id: str, enabled: bool) -> dict:
        """Enable or pause a schedule (operator). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('PATCH', f'/schedules/{schedule_id}', body={'enabled': enabled}, write=True)

    @mcp.tool()
    async def delete_schedule(schedule_id: str) -> dict:
        """Delete a schedule (operator). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('DELETE', f'/schedules/{schedule_id}', write=True)

    @mcp.tool()
    async def update_host_profile(host_id: str, profile: dict) -> dict:
        """Merge settings into a host profile: maintenance, watchdog, power control, engine profiles (admin). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('PATCH', f'/hosts/{host_id}/profile', body=profile, write=True)

    @mcp.tool()
    async def run_power_selftest(host_id: str) -> dict:
        """Test a host's power control (admin). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('POST', f'/hosts/{host_id}/power/selftest', write=True)

    @mcp.tool()
    async def uninstall_host_agent(host_id: str) -> dict:
        """Tell a host's agent to uninstall itself (admin). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('POST', f'/hosts/{host_id}/uninstall', write=True)

    @mcp.tool()
    async def delete_host(host_id: str, delete_results: bool = False) -> dict:
        """Remove a host, and its results only if delete_results is true (admin). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('DELETE', f'/hosts/{host_id}', {'delete_results': str(delete_results).lower()}, write=True)

    @mcp.tool()
    async def request_agent_update(host_id: str) -> dict:
        """Ask a host's agent to update itself (admin). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('POST', f'/hosts/{host_id}/update', write=True)

    @mcp.tool()
    async def cancel_agent_update(host_id: str) -> dict:
        """Withdraw a pending agent update (admin). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('DELETE', f'/hosts/{host_id}/update', write=True)

    @mcp.tool()
    async def update_recovery_settings(settings: dict) -> dict:
        """Save power recovery settings (admin). Requires RIGMETRIC_MCP_ALLOW_WRITE=1."""
        return await api('PUT', '/settings/recovery', body=settings, write=True)

    return mcp


class Require_Token:
    """ASGI wrapper for /mcp: the same callers as the API. An API token is required (a personal one with accounts, the one from Settings without);
    queue_run and cancel_job need the operator role, and with accounts the caller is recorded on what it queues. Cookies and the web interface are not
    accepted here, so a web page cannot drive it."""
    def __init__(self, inner, app):
        self.inner, self.app = inner, app

    async def _deny(self, send, status, message):
        await send({'type': 'http.response.start', 'status': status, 'headers': [(b'content-type', b'text/plain')]})
        await send({'type': 'http.response.body', 'body': message.encode()})

    async def _audit(self, principal, methods, calls, request):
        """The audit log says when MCP was used and which token used it: a connection (initialize) and every tool call."""
        from .auth import Get_ClientIp
        entries = [('mcp.connected', None)] * methods.count('initialize') + [('mcp.call', name) for name in calls]
        if not entries:
            return
        async with self.app.state.pool.connection() as conn:
            for action, target in entries:
                await Write_Audit(conn, principal, action, target, {}, Get_ClientIp(request))
            await conn.commit()

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.inner(scope, receive, send)
        from starlette.requests import Request
        request = Request(dict(scope, app=self.app, headers=[(k, v) for k, v in scope['headers'] if k != b'cookie']))
        principal = await Find_Principal(request, api_only=True)
        if principal is not None:
            principal.channel = 'mcp'   # what it does is audited as MCP, with the token's name
        if principal is None:
            return await self._deny(send, 401, 'a personal API token is required (Account, API tokens)' if Get_AuthMode() in ('multi', 'off') else 'an API token is required (Settings, API access)')
        if principal.must_change_password:
            return await self._deny(send, 403, 'change your password first')
        body = b''
        while True:   # read the request so the tool being called is known, then replay it to the real handler
            message = await receive()
            body += message.get('body', b'')
            if not message.get('more_body'):
                break
        try:
            data = json.loads(body or b'null')
            calls = [m.get('params', {}).get('name') for m in (data if isinstance(data, list) else [data]) if isinstance(m, dict) and m.get('method') == 'tools/call']
        except Exception:
            calls = []
        try:
            methods = [m.get('method') for m in (data if isinstance(data, list) else [data]) if isinstance(m, dict)]
        except Exception:
            methods = []
        await self._audit(principal, methods, calls, request)
        if {'queue_run', 'cancel_job'} & set(calls) and not principal.Allows('operator'):
            return await self._deny(send, 403, 'queueing or cancelling runs needs the operator role')
        replay = [{'type': 'http.request', 'body': body, 'more_body': False}]

        async def replay_receive():
            return replay.pop(0) if replay else await receive()
        token, header = current_principal.set(principal), auth_header.set(request.headers.get('authorization', ''))
        try:
            await self.inner(scope, replay_receive, send)
        finally:
            current_principal.reset(token)
            auth_header.reset(header)
