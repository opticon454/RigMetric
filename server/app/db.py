"""Connection pool and forward-only SQL migrations."""
import pathlib

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

MIGRATIONS = pathlib.Path(__file__).resolve().parent.parent / 'migrations'
LOCK_ID = 727301


async def Open_Pool(url, size=10):
    pool = AsyncConnectionPool(url, min_size=1, max_size=size, open=False, kwargs={'row_factory': dict_row, 'autocommit': False})
    await pool.open(wait=True, timeout=30)
    return pool


async def Invoke_Migrations(url):
    """Apply every migrations/NNN_*.sql not yet recorded, in order, under an advisory lock so two servers cannot race."""
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        await conn.execute('SELECT pg_advisory_lock(%s)', (LOCK_ID,))
        try:
            await conn.execute('CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())')
            done = {row[0] for row in await (await conn.execute('SELECT name FROM schema_migrations')).fetchall()}
            applied = []
            for path in sorted(MIGRATIONS.glob('*.sql')):
                if path.name in done:
                    continue
                async with conn.transaction():
                    await conn.execute(path.read_text(encoding='utf-8'))
                    await conn.execute('INSERT INTO schema_migrations (name) VALUES (%s)', (path.name,))
                applied.append(path.name)
            return applied
        finally:
            await conn.execute('SELECT pg_advisory_unlock(%s)', (LOCK_ID,))
