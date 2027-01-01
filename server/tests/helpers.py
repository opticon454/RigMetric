from playwright.async_api import expect
import asyncio
import socket
from contextlib import asynccontextmanager

import uvicorn

from psycopg.types.json import Jsonb


@asynccontextmanager
async def Run_App(app):
    """Run the app lifespan inside one task: the MCP session manager's task group must be entered and left by the same task."""
    ready, stop = asyncio.Event(), asyncio.Event()

    async def run():
        async with app.router.lifespan_context(app):
            ready.set()
            await stop.wait()

    task = asyncio.create_task(run())
    waiter = asyncio.create_task(ready.wait())
    await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
    if task.done():
        task.result()   # startup failed: raise why
    try:
        yield app
    finally:
        stop.set()
        await task


async def Add_TestRun(pool, kind='speed', family='fam', quant='Q4', tps=100.0, status='complete', host='H1', tags=('Coding',), vram_mib=None,
                       prompt_tokens=256, gpu_mode='a5000', engine='Momoe', scores=None, finished=None, host_id=None, settings=None, summary=None, identify=True, speed_samples=2):
    summary = {**({'medians': {'decode_tokens_per_second': tps, 'prefill_tokens_per_second': tps * 3, 'request_seconds': 1.0}} if tps is not None else {}),
               **({'method_id': 'test-method'} if kind == 'quality' else {}), **(summary or {})}   # quality is ranked within one test version
    raw = {'allocated_vram_mib': {'GPU-a': vram_mib}} if vram_mib else None
    if settings is None:
        settings = {}
    async with pool.connection() as conn:
        settings_val = Jsonb(settings) if settings is not None else Jsonb({})
        if host_id is None and identify:
            await conn.execute('INSERT INTO hosts (name) VALUES (%s) ON CONFLICT DO NOTHING', (host,))
            host_id = (await (await conn.execute('SELECT id FROM hosts WHERE name = %s', (host,))).fetchone())['id']
        row = await (await conn.execute(
            """INSERT INTO runs (kind, status, source, host_id, host_name, engine, family, quantisation, gpu_mode, prompt_tokens, tags, summary, raw, finished_at, settings)
               VALUES (%s, %s, 'live', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, now()), %s) RETURNING id""",
            (kind, status, host_id, host, engine, family, quant, gpu_mode, prompt_tokens, list(tags), Jsonb(summary), Jsonb(raw) if raw else None, finished, settings_val))).fetchone()
        if kind == 'speed' and tps is not None:
            await conn.execute("""INSERT INTO samples (run_id, seq, phase, ok, decode_tps)
                SELECT %s, seq, 'measured', true, %s FROM generate_series(1, %s) AS seq""", (row['id'], tps, speed_samples))
        for name, percent in (scores or {}).items():
            await conn.execute('INSERT INTO quality_scores (run_id, set_name, correct, total, percent) VALUES (%s, %s, %s, 100, %s)', (row['id'], name, percent, percent))
        await conn.commit()
    return row['id']


def Free_Port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Served:
    """A real uvicorn server on a free port; Stop and Start again keep the same port, like a restart."""
    def __init__(self, app, port=None):
        self.app, self.port = app, port or Free_Port()
        self.url = f'http://127.0.0.1:{self.port}'

    async def Start(self):
        self.server = uvicorn.Server(uvicorn.Config(self.app, host='127.0.0.1', port=self.port, log_level='warning', timeout_graceful_shutdown=2))   # open event streams must not block a restart
        self.task = asyncio.create_task(self.server.serve())
        for _ in range(200):
            if self.server.started:
                return
            await asyncio.sleep(0.05)
        raise RuntimeError('server did not start')

    async def Stop(self):
        self.server.should_exit = True
        await self.task


async def Tick(page, group, *values, untick=False):
    """Open the multi-value filter whose list is called `group` and tick (or untick) each value; with no values, tick its All option."""
    box = page.locator(f'details.multi:has([role=group][aria-label="{group}"])')
    if not await box.evaluate('d => d.open'):
        await box.locator('summary').click()
    for v in values:
        item = box.get_by_label(v, exact=True)
        await item.click()   # the list follows the address bar, so wait for it to catch up rather than check() straight away
        await expect(item).not_to_be_checked() if untick else await expect(item).to_be_checked()
    if not values:
        await box.get_by_label('All', exact=True).click()
    await page.keyboard.press('Escape')


async def Add_TestTelemetry(pool, run_id, readings):
    """Insert (device, metric, value) readings with the given run's ID."""
    async with pool.connection() as conn:
        async with conn.cursor() as cur:
            await cur.executemany('INSERT INTO telemetry (ts, run_id, device, metric, value) VALUES (now(), %s, %s, %s, %s)',
                                   [(run_id, *reading) for reading in readings])
