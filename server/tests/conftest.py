import os
import uuid
from contextlib import asynccontextmanager

import psycopg
import pytest
import pytest_asyncio

from app import db

ADMIN_URL = os.environ.get('RIGMETRIC_TEST_ADMIN_URL', 'postgresql://postgres:postgres@localhost:5432/postgres')


@asynccontextmanager
async def New_TestDatabase():
    name = 'rigmetric_test_' + uuid.uuid4().hex[:8]
    async with await psycopg.AsyncConnection.connect(ADMIN_URL, autocommit=True) as conn:
        await conn.execute(f'CREATE DATABASE {name}')
    url = ADMIN_URL.rsplit('/', 1)[0] + '/' + name
    try:
        await db.Invoke_Migrations(url)
        yield url
    finally:
        async with await psycopg.AsyncConnection.connect(ADMIN_URL, autocommit=True) as conn:
            await conn.execute(f'DROP DATABASE {name} WITH (FORCE)')


@pytest_asyncio.fixture(scope='session')
async def database_url():
    """A throwaway database per test session, dropped afterwards."""
    async with New_TestDatabase() as url:
        yield url


@pytest_asyncio.fixture(scope='session')
async def pool(database_url):
    pool = await db.Open_Pool(database_url)
    yield pool
    await pool.close()


@pytest.fixture(autouse=True)
def multi_user_by_default(monkeypatch):
    """The suite predates the single-user modes and signs in with accounts, so it starts in multi-user mode; the single-user tests switch it off."""
    monkeypatch.setenv('RIGMETRIC_MULTI_USER', 'true')


@pytest.fixture(autouse=True)
def fresh_sse_state():
    """A test server's shutdown makes sse-starlette remember 'the server is exiting' for the whole process; later streams (and MCP) then answer nothing."""
    try:
        from sse_starlette.sse import AppStatus
        AppStatus.should_exit = False
    except Exception:   # an sse-starlette without that flag needs no reset
        pass
