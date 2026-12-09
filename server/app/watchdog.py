"""Host liveness, outage history and optional power cycling through Home Assistant.

Power cycling is off until enabled in the shared defaults or a host override. Home Assistant credentials live in server secret files,
with legacy environment references retained for compatibility. `dry_run` logs what would happen and touches nothing.
"""
import asyncio
import os
import logging
from datetime import datetime, timezone

import httpx

from .events import Send_Event
from .recovery_settings import Get_Secret, Get_RecoverySettings, Get_EffectiveRecovery, Get_RecoveryToken

log = logging.getLogger('rigmetric.watchdog')
GRACE_SECONDS = 45


def Get_JobGraceSeconds():
    """How long a host may be gone before its running job is interrupted. A restarting agent usually returns within seconds and reports that it still holds
    the job; this only catches a host that does not come back. A reconnect without the job interrupts it at once."""
    return float(os.environ.get('RIGMETRIC_JOB_GRACE_SECONDS', 600))


async def Cycle_Power(app, conn, host, power):
    """Switch the host's smart plug off, wait, switch it on. Returns a short result string."""
    if power.get('dry_run'):
        await Send_Event(conn, 'host.power_cycle_dry_run', host_id=host['id'], payload={'host': host['name'], 'entity': power.get('entity')})
        return 'dry run'
    token = Get_RecoveryToken(power)
    if not token or not power.get('url') or not power.get('entity'):
        await Send_Event(conn, 'host.power_cycle_failed', host_id=host['id'], payload={'host': host['name'], 'reason': 'power control is incomplete (Home Assistant address, power switch or access token missing)'})
        return 'incomplete'
    headers = {'Authorization': f'Bearer {token}'}
    try:
        async with httpx.AsyncClient(base_url=power['url'], headers=headers, timeout=15, transport=getattr(app.state, 'ha_transport', None)) as ha:
            (await ha.post('/api/services/switch/turn_off', json={'entity_id': power['entity']})).raise_for_status()
            await asyncio.sleep(float(power.get('off_seconds', 10)))
            (await ha.post('/api/services/switch/turn_on', json={'entity_id': power['entity']})).raise_for_status()
            if power.get('notify'):
                await ha.post(f"/api/services/notify/{power['notify'].removeprefix('notify.')}", json={'title': f"{host['name']} power cycled", 'message': 'The watchdog switched the plug off and on.'})
    except Exception as error:
        await Send_Event(conn, 'host.power_cycle_failed', host_id=host['id'], payload={'host': host['name'], 'reason': repr(error)})
        return 'failed'
    await conn.execute('UPDATE outages SET cycles = cycles + 1 WHERE host_id = %s AND ended_at IS NULL', (host['id'],))
    await Send_Event(conn, 'host.power_cycle', host_id=host['id'], payload={'host': host['name']})
    return 'cycled'


async def Probe_Host(probe):
    """Is the machine itself answering, whatever its agent is doing? A TCP connection to `host`:`port` (and, when `expect` is set, a banner that
    starts with it, such as SSH-). Any failure or timeout means no."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(probe['host'], int(probe['port'])), float(probe.get('timeout_seconds', 5)))
    except Exception:
        return False
    try:
        if probe.get('expect'):
            banner = await asyncio.wait_for(reader.read(64), float(probe.get('timeout_seconds', 5)))
            return banner.decode(errors='replace').startswith(probe['expect'])
        return True
    except Exception:
        return False
    finally:
        writer.close()


async def Note_Once(conn, host, outage_started, event_type, payload):
    """Record an event once per outage, so a long outage does not fill the log."""
    seen = await (await conn.execute('SELECT 1 FROM events WHERE type = %s AND host_id = %s AND ts >= %s', (event_type, host['id'], outage_started))).fetchone()
    if seen is None:
        await Send_Event(conn, event_type, host_id=host['id'], payload=payload)


async def Run_PowerSelfTest(app, host):
    """Prove the Home Assistant path end to end without touching the host's power: the plug's LED switch is turned off and back to what it was.

    The profile names the LED entity as `power.selftest_entity`. The power entity itself is never switched. Returns a result dict; never raises.
    """
    async with app.state.pool.connection() as conn:
        settings = await Get_RecoverySettings(conn)
        power = Get_EffectiveRecovery(settings, host['profile'])['power']
        token = Get_RecoveryToken(power)
    led = power.get('selftest_entity')
    steps = []
    if not led or not power.get('url'):
        return {'ok': False, 'steps': steps, 'error': 'set the Home Assistant address in Settings and the plug\'s LED switch for this host first'}
    if led == power.get('entity'):
        return {'ok': False, 'steps': steps, 'error': 'The LED switch must differ from the power switch: this test never switches power'}
    if not token:
        return {'ok': False, 'steps': steps, 'error': 'the Home Assistant access token was not found; configure it in Settings'}
    try:
        async with httpx.AsyncClient(base_url=power['url'], headers={'Authorization': f'Bearer {token}'}, timeout=15, transport=getattr(app.state, 'ha_transport', None)) as ha:
            before = (await ha.get(f'/api/states/{led}'))
            before.raise_for_status()
            was = before.json()['state']
            steps.append({'step': 'read', 'state': was})
            if was not in ('on', 'off'):
                return {'ok': False, 'steps': steps, 'error': f'{led} is {was!r}, not on or off'}
            (await ha.post('/api/services/switch/turn_off' if was == 'on' else '/api/services/switch/turn_on', json={'entity_id': led})).raise_for_status()
            steps.append({'step': 'toggled', 'to': 'off' if was == 'on' else 'on'})
            await asyncio.sleep(float(power.get('selftest_seconds', 2)))
            (await ha.post(f'/api/services/switch/turn_{was}', json={'entity_id': led})).raise_for_status()   # always put it back
            after = None
            for _ in range(int(power.get('selftest_wait_seconds', 15) * 2)):   # a plug takes a moment to report its new state, so wait for it
                after = (await ha.get(f'/api/states/{led}')).json()['state']
                if after == was:
                    break
                await asyncio.sleep(0.5)
            steps.append({'step': 'restored', 'state': after})
            if power.get('notify'):
                (await ha.post(f"/api/services/notify/{power['notify'].removeprefix('notify.')}", json={'title': 'Power control self-test', 'message': f"{host['name']}: Home Assistant control and notification work. No power was touched."})).raise_for_status()
                steps.append({'step': 'notified'})
            return {'ok': after == was, 'steps': steps, 'error': None if after == was else f'{led} is {after!r}, expected {was!r}'}
    except Exception as error:
        return {'ok': False, 'steps': steps, 'error': repr(error)}


async def Check_Hosts(app, now=None):
    now = now or datetime.now(timezone.utc)
    async with app.state.pool.connection() as conn:
        # One pass at a time across every server process: two passes at once would open the same outage or cycle the same plug twice.
        await conn.execute('SELECT pg_advisory_xact_lock(727302)')
        hosts = await (await conn.execute('SELECT id, name, profile, last_seen FROM hosts WHERE last_seen IS NOT NULL')).fetchall()
        settings = await Get_RecoverySettings(conn)
        for host in hosts:
            profile = host['profile'] or {}
            if app.state.agents.Is_Connected(host['id']) or profile.get('maintenance'):
                continue
            down = (now - host['last_seen']).total_seconds()
            if down >= Get_JobGraceSeconds():
                # Recheck after taking the same host lock as the reconnect transaction.
                await conn.execute('SELECT id FROM hosts WHERE id = %s FOR NO KEY UPDATE', (host['id'],))
                if app.state.agents.Is_Connected(host['id']):
                    continue
                from .agent_ws import Mark_Interrupted   # imported here: agent_ws also depends on this package
                await Mark_Interrupted(conn, host['id'])
            if down < GRACE_SECONDS:
                continue
            outage = await (await conn.execute('SELECT id FROM outages WHERE host_id = %s AND ended_at IS NULL', (host['id'],))).fetchone()
            if outage is None:
                run = await (await conn.execute("SELECT id FROM runs WHERE host_id = %s AND status = 'running' ORDER BY started_at DESC LIMIT 1", (host['id'],))).fetchone()
                await conn.execute('INSERT INTO outages (host_id, run_id, started_at) VALUES (%s, %s, %s) ON CONFLICT (host_id) WHERE ended_at IS NULL DO NOTHING', (host['id'], run['id'] if run else None, host['last_seen']))
                await Send_Event(conn, 'host.outage', host_id=host['id'], run_id=run['id'] if run else None, payload={'host': host['name'], 'since': host['last_seen']})
            recovery = Get_EffectiveRecovery(settings, profile)
            power, rules = recovery['power'], recovery['watchdog']
            if power.get('enabled') and down >= float(rules.get('down_minutes', 5)) * 60:
                # A missing agent is not proof the machine is dead: a crashed agent on a healthy host must never cost it its power.
                # Cycling needs an independent probe that also fails, or an explicit allow_agent_only.
                started = (await (await conn.execute('SELECT started_at FROM outages WHERE host_id = %s AND ended_at IS NULL', (host['id'],))).fetchone())['started_at']
                if rules.get('probe'):
                    if await Probe_Host(rules['probe']):
                        await Note_Once(conn, host, started, 'host.agent_down_host_up', {'host': host['name'], 'note': 'the agent is gone but the machine still answers its probe, so power was not cycled'})
                        continue
                elif not rules.get('allow_agent_only'):
                    await Note_Once(conn, host, started, 'host.power_cycle_blocked', {'host': host['name'], 'note': 'set watchdog.probe (for example the SSH port) so a dead agent is not mistaken for a dead machine; or set allow_agent_only'})
                    continue
                recent = await (await conn.execute(
                    "SELECT count(*) AS n, max(ts) AS last FROM events WHERE type IN ('host.power_cycle', 'host.power_cycle_dry_run') AND host_id = %s AND ts >= now() - interval '6 hours'",
                    (host['id'],))).fetchone()
                spaced = recent['last'] is None or (now - recent['last']).total_seconds() >= float(rules.get('recover_minutes', 10)) * 60
                if recent['n'] < int(rules.get('max_cycles_6h', 3)) and spaced:
                    await Cycle_Power(app, conn, host, power)
        await conn.commit()


async def Run_Watchdog(app, interval=10.0):
    while True:
        try:
            await Check_Hosts(app)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception('watchdog check failed')
        await asyncio.sleep(interval)
