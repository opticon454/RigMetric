import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest_asyncio
from psycopg.types.json import Jsonb

from app import main, scheduler, watchdog
from tests.helpers import Run_App


@pytest_asyncio.fixture
async def app(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '600')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    monkeypatch.setenv('FAKE_HA_TOKEN', 'ha-secret')
    async def Wait_ForCancellation(*args):
        # These tests drive Check_Hosts explicitly; the startup pass would race their fixtures.
        await asyncio.Event().wait()
    monkeypatch.setattr(main, 'Run_Watchdog', Wait_ForCancellation)
    application = main.Create_App()
    async with Run_App(application):
        yield application


class FakeHa:
    def __init__(self):
        self.calls = []

    def __call__(self, request: httpx.Request):
        self.calls.append((request.url.path, json.loads(request.content or b'{}'), request.headers.get('authorization')))
        return httpx.Response(200, json=[])


async def Add_Host(app, name, profile, seen_ago_s=600):
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute("INSERT INTO hosts (name, profile, last_seen, status) VALUES (%s, %s, now() - make_interval(secs => %s), 'offline') RETURNING id, name",
                                        (name, Jsonb(profile), seen_ago_s))).fetchone()
        await conn.commit()
    return row


POWER = {'enabled': True, 'url': 'http://ha.test', 'entity': 'switch.test_host', 'token_secret': 'FAKE_HA_TOKEN', 'off_seconds': 0, 'notify': 'phone'}


async def test_outage_is_recorded_and_power_cycle_runs_once_within_the_recovery_window(app):
    ha = FakeHa()
    app.state.ha_transport = httpx.MockTransport(ha)
    host = await Add_Host(app, 'wd-1', {'power': POWER, 'watchdog': {'down_minutes': 5, 'recover_minutes': 10, 'max_cycles_6h': 3, 'allow_agent_only': True}})
    await watchdog.Check_Hosts(app)
    await watchdog.Check_Hosts(app)   # second pass inside the recovery window must not cycle again
    paths = [c[0] for c in ha.calls]
    assert paths == ['/api/services/switch/turn_off', '/api/services/switch/turn_on', '/api/services/notify/phone']
    assert ha.calls[0][1] == {'entity_id': 'switch.test_host'} and ha.calls[0][2] == 'Bearer ha-secret'
    async with app.state.pool.connection() as conn:
        outage = await (await conn.execute('SELECT * FROM outages WHERE host_id = %s', (host['id'],))).fetchall()
    assert len(outage) == 1 and outage[0]['ended_at'] is None and outage[0]['cycles'] == 1


async def test_power_cycling_is_off_unless_enabled_and_respects_maintenance_and_dry_run(app):
    ha = FakeHa()
    app.state.ha_transport = httpx.MockTransport(ha)
    await Add_Host(app, 'wd-default-off', {'power': {**POWER, 'enabled': False}})
    await Add_Host(app, 'wd-no-power', {})
    await Add_Host(app, 'wd-maint', {'power': POWER, 'maintenance': True})
    dry = await Add_Host(app, 'wd-dry', {'power': {**POWER, 'dry_run': True}, 'watchdog': {'allow_agent_only': True}})
    await watchdog.Check_Hosts(app)
    assert ha.calls == []   # nothing touched a real plug
    async with app.state.pool.connection() as conn:
        outages = {r['name'] for r in await (await conn.execute('SELECT h.name FROM outages o JOIN hosts h ON h.id = o.host_id')).fetchall()}
        dry_events = await (await conn.execute("SELECT 1 FROM events WHERE type = 'host.power_cycle_dry_run' AND host_id = %s", (dry['id'],))).fetchall()
    assert {'wd-default-off', 'wd-no-power', 'wd-dry'} <= outages and 'wd-maint' not in outages   # maintenance suppresses even the outage
    assert len(dry_events) == 1


async def test_missing_token_fails_safely_and_brief_drops_are_ignored(app):
    ha = FakeHa()
    app.state.ha_transport = httpx.MockTransport(ha)
    bad = await Add_Host(app, 'wd-notoken', {'power': {**POWER, 'token_secret': 'NO_SUCH_SECRET'}, 'watchdog': {'allow_agent_only': True}})
    blip = await Add_Host(app, 'wd-blip', {'power': POWER, 'watchdog': {'allow_agent_only': True}}, seen_ago_s=10)
    await watchdog.Check_Hosts(app)
    assert ha.calls == []
    async with app.state.pool.connection() as conn:
        failed = await (await conn.execute("SELECT payload FROM events WHERE type = 'host.power_cycle_failed' AND host_id = %s", (bad['id'],))).fetchall()
        blip_outage = await (await conn.execute('SELECT 1 FROM outages WHERE host_id = %s', (blip['id'],))).fetchall()
    assert len(failed) == 1 and 'incomplete' in failed[0]['payload']['reason'] and blip_outage == []


async def test_cycle_cap_per_six_hours(app):
    ha = FakeHa()
    app.state.ha_transport = httpx.MockTransport(ha)
    host = await Add_Host(app, 'wd-cap', {'power': POWER, 'watchdog': {'down_minutes': 1, 'recover_minutes': 0, 'max_cycles_6h': 2, 'allow_agent_only': True}})
    for _ in range(4):
        await watchdog.Check_Hosts(app)
    assert [c[0] for c in ha.calls].count('/api/services/switch/turn_off') == 2


async def test_due_schedule_queues_a_job_and_missed_schedule_is_recorded(app):
    pool = app.state.pool
    async with pool.connection() as conn:
        host = await (await conn.execute("INSERT INTO hosts (name) VALUES ('sch-1') RETURNING id")).fetchone()
        plan = await (await conn.execute("INSERT INTO plans (name, steps) VALUES ('sp', %s) RETURNING id", (Jsonb([{'test': 'speed.short'}]),))).fetchone()
        now = datetime.now(timezone.utc)
        recent = await (await conn.execute("INSERT INTO schedules (plan_id, host_id, kind, cron, tz, next_run_at) VALUES (%s, %s, 'cron', '0 2 * * *', 'Australia/Perth', %s) RETURNING id",
                                           (plan['id'], host['id'], now - timedelta(seconds=5)))).fetchone()
        old = await (await conn.execute("INSERT INTO schedules (plan_id, host_id, kind, run_at, next_run_at, misfire) VALUES (%s, %s, 'once', %s, %s, 'skip') RETURNING id",
                                        (plan['id'], host['id'], now - timedelta(hours=3), now - timedelta(hours=3)))).fetchone()
        late = await (await conn.execute("INSERT INTO schedules (plan_id, host_id, kind, run_at, next_run_at, misfire) VALUES (%s, %s, 'once', %s, %s, 'run_late') RETURNING id",
                                         (plan['id'], host['id'], now - timedelta(hours=1), now - timedelta(hours=1)))).fetchone()
        await conn.commit()
    await scheduler.Tick(app)
    async with pool.connection() as conn:
        jobs = {r['schedule_id']: r for r in await (await conn.execute('SELECT * FROM jobs WHERE host_id = %s', (host['id'],))).fetchall()}
        after = {r['id']: r for r in await (await conn.execute('SELECT id, enabled, next_run_at FROM schedules WHERE host_id = %s', (host['id'],))).fetchall()}
    assert jobs[recent['id']]['trigger'] == 'schedule' and jobs[recent['id']]['status'] == 'queued'
    assert jobs[old['id']]['status'] == 'missed' and 'skipped' in jobs[old['id']]['reason']
    assert jobs[late['id']]['status'] == 'queued'   # run_late schedules still run; the dispatcher then writes why it is waiting
    async with pool.connection() as conn:
        queued = await (await conn.execute("SELECT payload FROM events WHERE type = 'job.queued' AND (payload->>'job_id') = %s", (str(jobs[late['id']]['id']),))).fetchone()
    assert queued['payload']['late_seconds'] >= 3500
    assert after[recent['id']]['enabled'] and after[recent['id']]['next_run_at'] > datetime.now(timezone.utc)   # cron advances
    assert not after[old['id']]['enabled'] and not after[late['id']]['enabled']   # one-off schedules switch themselves off


async def test_due_schedule_with_removed_test_is_skipped(app):
    pool = app.state.pool
    async with pool.connection() as conn:
        host = await (await conn.execute("INSERT INTO hosts (name) VALUES ('retired-tests') RETURNING id")).fetchone()
        plan = await (await conn.execute(
            "INSERT INTO plans (name, steps) VALUES ('retired', %s) RETURNING id",
            (Jsonb([{'test': 'quality.mmlu'}]),),
        )).fetchone()
        now = datetime.now(timezone.utc)
        await conn.execute(
            "INSERT INTO schedules (plan_id, host_id, kind, run_at, next_run_at) VALUES (%s, %s, 'once', %s, %s)",
            (plan['id'], host['id'], now, now),
        )
    await scheduler.Tick(app)
    async with pool.connection() as conn:
        job = await (await conn.execute('SELECT status, reason FROM jobs WHERE host_id = %s', (host['id'],))).fetchone()
    assert job == {'status': 'skipped', 'reason': "step 1: unknown test 'quality.mmlu'"}


class FakeHaWithState(FakeHa):
    def __init__(self, led_state='on'):
        super().__init__()
        self.led = led_state

    def __call__(self, request: httpx.Request):
        path = request.url.path
        if request.method == 'GET' and path.startswith('/api/states/'):
            return httpx.Response(200, json={'entity_id': path.rsplit('/', 1)[-1], 'state': self.led})
        if path.endswith('turn_off'):
            self.led = 'off'
        if path.endswith('turn_on'):
            self.led = 'on'
        return super().__call__(request)


async def test_selftest_toggles_only_the_led_and_puts_it_back(app):
    ha = FakeHaWithState('on')
    app.state.ha_transport = httpx.MockTransport(ha)
    power = {**POWER, 'selftest_entity': 'switch.test_host_led', 'selftest_seconds': 0}
    host = await Add_Host(app, 'st-1', {'power': power})
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute('SELECT id, name, profile FROM hosts WHERE id = %s', (host['id'],))).fetchone()
    result = await watchdog.Run_PowerSelfTest(app, row)
    assert result['ok'] and [s['step'] for s in result['steps']] == ['read', 'toggled', 'restored', 'notified']
    switched = [c[1]['entity_id'] for c in ha.calls if 'services/switch' in c[0]]
    assert switched == ['switch.test_host_led', 'switch.test_host_led'] and 'switch.test_host' not in switched   # the power entity is never touched
    assert ha.led == 'on'


async def test_selftest_restores_an_led_that_was_off_and_refuses_unsafe_or_incomplete_settings(app):
    ha = FakeHaWithState('off')
    app.state.ha_transport = httpx.MockTransport(ha)
    async def run(profile):
        h = await Add_Host(app, f"st-{uuid.uuid4().hex[:10]}", profile)   # object ids get reused, so they make poor names
        async with app.state.pool.connection() as conn:
            row = await (await conn.execute('SELECT id, name, profile FROM hosts WHERE id = %s', (h['id'],))).fetchone()
        return await watchdog.Run_PowerSelfTest(app, row)
    ok = await run({'power': {**POWER, 'selftest_entity': 'switch.led', 'selftest_seconds': 0}})
    assert ok['ok'] and ha.led == 'off'   # it was off, so it is left off
    assert 'LED switch must differ from the power switch' in (await run({'power': {**POWER, 'selftest_entity': POWER['entity']}}))['error']
    assert 'LED switch' in (await run({'power': POWER}))['error']
    assert 'was not found' in (await run({'power': {**POWER, 'selftest_entity': 'switch.led', 'token_secret': 'NOPE'}}))['error']


class SlowToReport(FakeHaWithState):
    """A plug that keeps reporting its old state for the first few reads after a switch command, like a real one."""
    def __init__(self):
        super().__init__('on')
        self.stale_reads = 0

    def __call__(self, request: httpx.Request):
        if request.method == 'GET' and self.stale_reads > 0:
            self.stale_reads -= 1
            return httpx.Response(200, json={'state': 'off'})
        if request.method == 'POST' and request.url.path.endswith('turn_on'):
            self.stale_reads = 3
        return super().__call__(request)


async def test_selftest_waits_for_a_slow_plug_to_report_the_restored_state(app):
    ha = SlowToReport()
    app.state.ha_transport = httpx.MockTransport(ha)
    h = await Add_Host(app, 'st-slow', {'power': {**POWER, 'notify': None, 'selftest_entity': 'switch.led', 'selftest_seconds': 0}})
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute('SELECT id, name, profile FROM hosts WHERE id = %s', (h['id'],))).fetchone()
    result = await watchdog.Run_PowerSelfTest(app, row)
    assert result['ok'], result


async def test_two_watchdog_passes_at_once_open_one_outage_and_cycle_once(app):
    import asyncio
    ha = FakeHa()
    app.state.ha_transport = httpx.MockTransport(ha)
    host = await Add_Host(app, 'wd-race', {'power': {**POWER, 'entity': 'switch.race_plug'}, 'watchdog': {'down_minutes': 1, 'recover_minutes': 10, 'max_cycles_6h': 3, 'allow_agent_only': True}})
    await asyncio.gather(*[watchdog.Check_Hosts(app) for _ in range(5)])
    mine = [c for c in ha.calls if c[1].get('entity_id') == 'switch.race_plug']   # other tests' hosts share this database and may cycle their own plugs
    assert [c[0] for c in mine].count('/api/services/switch/turn_off') == 1
    async with app.state.pool.connection() as conn:
        outages = await (await conn.execute('SELECT 1 FROM outages WHERE host_id = %s', (host['id'],))).fetchall()
    assert len(outages) == 1


async def test_a_dead_agent_on_a_machine_that_still_answers_never_loses_its_power(app):
    import asyncio
    ha = FakeHa()
    app.state.ha_transport = httpx.MockTransport(ha)
    server = await asyncio.start_server(lambda r, w: (w.write(b'SSH-2.0-test\r\n'), w.close()), '127.0.0.1', 0)
    port = server.sockets[0].getsockname()[1]
    try:
        h = await Add_Host(app, 'wd-alive', {'power': {**POWER, 'entity': 'switch.alive_plug'}, 'watchdog': {'down_minutes': 1, 'probe': {'host': '127.0.0.1', 'port': port, 'expect': 'SSH-'}}})
        await watchdog.Check_Hosts(app)
        await watchdog.Check_Hosts(app)
    finally:
        server.close()
        await server.wait_closed()
    assert [c for c in ha.calls if c[1].get('entity_id') == 'switch.alive_plug'] == []
    async with app.state.pool.connection() as conn:
        outage = await (await conn.execute('SELECT 1 FROM outages WHERE host_id = %s', (h['id'],))).fetchall()
        notes = await (await conn.execute("SELECT 1 FROM events WHERE type = 'host.agent_down_host_up' AND host_id = %s", (h['id'],))).fetchall()
    assert len(outage) == 1 and len(notes) == 1   # the outage is recorded, the reason power was left alone is noted once


async def test_when_the_probe_fails_too_the_machine_is_cycled_and_without_any_probe_it_is_not(app):
    import socket
    ha = FakeHa()
    app.state.ha_transport = httpx.MockTransport(ha)
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    dead_port = s.getsockname()[1]
    s.close()   # nothing listens here
    await Add_Host(app, 'wd-dead', {'power': {**POWER, 'entity': 'switch.dead_plug'}, 'watchdog': {'down_minutes': 1, 'probe': {'host': '127.0.0.1', 'port': dead_port, 'timeout_seconds': 1}}})
    blind = await Add_Host(app, 'wd-noprobe', {'power': {**POWER, 'entity': 'switch.noprobe_plug'}, 'watchdog': {'down_minutes': 1}})
    await watchdog.Check_Hosts(app)
    assert [c[0] for c in ha.calls if c[1].get('entity_id') == 'switch.dead_plug'].count('/api/services/switch/turn_off') == 1
    assert [c for c in ha.calls if c[1].get('entity_id') == 'switch.noprobe_plug'] == []   # no independent evidence, so no power cut
    async with app.state.pool.connection() as conn:
        blocked = await (await conn.execute("SELECT payload FROM events WHERE type = 'host.power_cycle_blocked' AND host_id = %s", (blind['id'],))).fetchall()
    assert len(blocked) == 1 and 'watchdog.probe' in blocked[0]['payload']['note']


async def test_a_running_job_is_interrupted_only_after_its_host_has_been_gone_past_the_job_grace(app):
    """An agent that restarts or drops its connection may still be carrying out its job (its tool outlives it); only a host that stays gone loses it."""
    host = await Add_Host(app, 'wd-grace', {}, seen_ago_s=120)   # past the 45 s outage grace, well inside the job grace
    async with app.state.pool.connection() as conn:
        job = await (await conn.execute("INSERT INTO jobs (host_id, trigger, status, steps, progress, attempts, started_at) VALUES (%s, 'manual', 'running', %s, %s, 1, now()) RETURNING id",
                                        (host['id'], Jsonb([{'test': 'speed.short'}, {'test': 'quality.reasoning'}]), Jsonb({'step_index': 1})))).fetchone()
        await conn.commit()
    await watchdog.Check_Hosts(app)
    async with app.state.pool.connection() as conn:
        assert (await (await conn.execute('SELECT status FROM jobs WHERE id = %s', (job['id'],))).fetchone())['status'] == 'running'
        await conn.execute("UPDATE hosts SET last_seen = now() - interval '11 minutes' WHERE id = %s", (host['id'],))
        await conn.commit()
    await watchdog.Check_Hosts(app)
    async with app.state.pool.connection() as conn:
        assert (await (await conn.execute('SELECT status FROM jobs WHERE id = %s', (job['id'],))).fetchone())['status'] == 'interrupted'
        resume = await (await conn.execute("SELECT steps FROM jobs WHERE host_id = %s AND trigger = 'resume'", (host['id'],))).fetchall()
    assert len(resume) == 1 and [s['test'] for s in resume[0]['steps']] == ['quality.reasoning']   # resumed from the unfinished step
