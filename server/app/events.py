"""Live events: every change is a row in `events`; a trigger sends NOTIFY; each server worker LISTENs and fans out to browsers.

A browser that reconnects sends Last-Event-ID and is caught up from the table, so nothing is missed. A slow browser whose queue fills is
told to resync instead of silently losing a state change.
"""
import asyncio
import json
import logging

import psycopg
from psycopg.types.json import Jsonb

log = logging.getLogger('rigmetric.events')
QUEUE_SIZE = 2000


def Dump_Json(value):
    return json.dumps(value, default=str, separators=(',', ':'))


async def Send_Event(conn, event_type, host_id=None, run_id=None, payload=None):
    """Insert an event on the caller's connection, so it commits (and notifies) with the change it describes."""
    row = await (await conn.execute('INSERT INTO events (type, host_id, run_id, payload) VALUES (%s, %s, %s, %s) RETURNING id',
                                    (event_type, host_id, run_id, Jsonb(payload or {}, dumps=Dump_Json)))).fetchone()
    return row['id']


class EventHub:
    def __init__(self, url, pool):
        self.url, self.pool = url, pool
        self.last_id = 0
        self.subscribers = set()
        self.task = None

    async def Start(self):
        async with self.pool.connection() as conn:
            row = await (await conn.execute('SELECT COALESCE(MAX(id), 0) AS id FROM events')).fetchone()
            self.last_id = row['id']
        self.task = asyncio.create_task(self._Listen())

    async def Stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def _Listen(self):
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(self.url, autocommit=True) as conn:
                    await conn.execute('LISTEN rigmetric_events')
                    await self._Drain()   # anything written while we were not listening
                    async for _ in conn.notifies():
                        await self._Drain()
            except asyncio.CancelledError:
                raise
            except Exception as error:   # reconnect: a database restart must not end live updates
                log.warning('event listener lost its connection: %s', error)
                await asyncio.sleep(1)

    async def _Drain(self):
        async with self.pool.connection() as conn:
            rows = await (await conn.execute('SELECT id, ts, type, host_id, run_id, payload FROM events WHERE id > %s ORDER BY id LIMIT 5000',
                                             (self.last_id,))).fetchall()
        for row in rows:
            self.last_id = row['id']
            for queue in list(self.subscribers):
                if queue.full():
                    queue.overflow = True
                else:
                    queue.put_nowait(row)

    async def Get_Since(self, last_id, limit=1000):
        async with self.pool.connection() as conn:
            return await (await conn.execute('SELECT id, ts, type, host_id, run_id, payload FROM events WHERE id > %s ORDER BY id LIMIT %s',
                                             (last_id, limit))).fetchall()

    async def Watch(self, last_id=None, heartbeat=15.0):
        """Yield SSE text frames. Subscribes first, then replays history, so no event falls in the gap."""
        queue = asyncio.Queue(QUEUE_SIZE)
        queue.overflow = False
        self.subscribers.add(queue)
        try:
            if last_id is None:   # a fresh page starts from now, not from whatever the listener has drained so far
                async with self.pool.connection() as conn:
                    last_id = (await (await conn.execute('SELECT COALESCE(MAX(id), 0) AS id FROM events')).fetchone())['id']
            seen = last_id
            for row in await self.Get_Since(seen):
                seen = row['id']
                yield Format_Frame(row)
            yield ': connected\n\n'
            while True:
                try:
                    row = await asyncio.wait_for(queue.get(), heartbeat)
                except asyncio.TimeoutError:
                    yield ': keep-alive\n\n'
                    continue
                if queue.overflow:
                    queue.overflow = False
                    while not queue.empty():
                        queue.get_nowait()
                    yield 'event: resync\ndata: {}\n\n'
                    continue
                if row['id'] > seen:
                    seen = row['id']
                    yield Format_Frame(row)
        finally:
            self.subscribers.discard(queue)


def Format_Frame(row):
    body = {'id': row['id'], 'ts': row['ts'], 'type': row['type'], 'host_id': row['host_id'], 'run_id': row['run_id'], 'payload': row['payload']}
    return f"id: {row['id']}\nevent: {row['type']}\ndata: {Dump_Json(body)}\n\n"
