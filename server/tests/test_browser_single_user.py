"""The single-user modes in a real browser: no accounts, no By column, no password or one shared password, and the API token page."""
import asyncio
import re

import pytest_asyncio
from playwright.async_api import expect

from app import main
from tests.helpers import Served
from tests.test_browser import browser, built_web, page  # noqa: F401  (fixtures)

PASSWORD = 'one shared access password'


async def Serve(database_url, monkeypatch, shared):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.delenv('RIGMETRIC_AUTH', raising=False)
    monkeypatch.setenv('RIGMETRIC_MULTI_USER', 'false')
    monkeypatch.setenv('RIGMETRIC_SHARED_SECRET', 'true' if shared else 'false')
    monkeypatch.setenv('RIGMETRIC_ACCESS_PASSWORD', PASSWORD)
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '0.3')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    app = main.Create_App()
    served = Served(app)
    await served.Start()
    async with app.state.pool.connection() as conn:   # the database is shared by the whole run: start without tokens
        await conn.execute('DELETE FROM access_tokens')
        await conn.commit()
    return served


@pytest_asyncio.fixture
async def open_site(database_url, monkeypatch):
    served = await Serve(database_url, monkeypatch, shared=False)
    yield served
    await served.Stop()


@pytest_asyncio.fixture
async def shared_site(database_url, monkeypatch):
    served = await Serve(database_url, monkeypatch, shared=True)
    yield served
    await served.Stop()


async def test_open_mode_needs_no_sign_in_hides_accounts_and_makes_the_api_token_in_settings(open_site, page):
    await page.add_init_script("Object.defineProperty(navigator, 'clipboard', { value: { writeText: async t => { window.__copied = t } } })")   # capture what the Copy button writes
    await page.goto(open_site.url + '/schedules')
    await expect(page.locator('.live')).to_be_visible(timeout=8000)   # straight in: no sign-in page
    nav = page.get_by_role('navigation', name='Main')
    await expect(nav.get_by_role('link', name='Audit', exact=True)).to_be_visible()   # the audit log exists in every mode
    await expect(nav.get_by_role('link', name='People', exact=True)).to_have_count(0)
    await expect(page.get_by_role('link', name='Account')).to_have_count(0)
    await expect(page.get_by_role('button', name='Sign out')).to_have_count(0)
    await expect(page.locator('.usermenu')).to_contain_text('Open access')
    await expect(page.locator('.job-table th', has_text='By')).to_be_hidden()   # nobody is recorded as having queued a run
    await page.goto(open_site.url + '/people')
    await expect(page.get_by_role('heading', name='Recommendations by task')).to_be_visible()   # no accounts page to open
    await page.goto(open_site.url + '/audit')
    await expect(page.get_by_role('columnheader', name='Via')).to_be_visible()
    await expect(page.get_by_label('Person')).to_have_count(0)
    await page.goto(open_site.url + '/settings')
    await page.get_by_role('tab', name='API access').click()
    await expect(page.get_by_text('Open access.')).to_be_visible()
    await expect(page.get_by_text('Tokens let scripts and AI command lines')).to_be_visible()   # the tab explains itself
    await expect(page.get_by_text('No tokens yet')).to_be_visible()
    await page.get_by_label('Name').fill('Claude Code')
    await page.get_by_role('button', name='Make a token').click()
    await expect(page.locator('code.token')).to_have_text(re.compile(r'^rma_'))
    await expect(page.get_by_text('Copied')).to_have_count(0)   # the copy button has not been used yet
    await page.get_by_role('button', name='Copy token').click()
    await expect(page.get_by_text('Copied')).to_be_visible()
    assert await page.evaluate('window.__copied') == await page.locator('code.token').inner_text()
    row = page.locator('tbody tr', has_text='Claude Code')
    await expect(row).to_contain_text('never')   # created today, not used yet; the secret itself is not in the list
    assert 'rma_' not in await row.inner_text()
    async def answer(dialog):
        await dialog.accept('Claude Code 2' if dialog.type == 'prompt' else None)
    page.on('dialog', lambda d: asyncio.ensure_future(answer(d)))
    await page.get_by_role('button', name='Rename Claude Code').click()
    await expect(page.locator('tbody tr', has_text='Claude Code 2')).to_be_visible()
    first = await page.locator('code.token').inner_text()
    await page.get_by_role('button', name='Reset Claude Code 2').click()
    await expect(page.locator('code.token')).not_to_have_text(first)   # a new secret under the same name
    await page.get_by_role('button', name='Remove Claude Code 2').click()
    await expect(page.get_by_text('No tokens yet')).to_be_visible()
    assert page.problems == []


async def test_shared_secret_mode_asks_for_one_password_only(shared_site, page):
    await page.goto(shared_site.url + '/')
    await expect(page.get_by_role('heading', name='Sign in')).to_be_visible()
    await expect(page.get_by_label('Username')).to_have_count(0)
    await page.get_by_label('Password').fill('not the password')
    await page.get_by_role('button', name='Sign in').click()
    await expect(page.get_by_role('alert')).to_contain_text('wrong password')
    await page.get_by_label('Password').fill(PASSWORD)
    await page.get_by_role('button', name='Sign in').click()
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    await expect(page.get_by_role('navigation', name='Main').get_by_role('link', name='People', exact=True)).to_have_count(0)
    await expect(page.locator('.usermenu')).not_to_contain_text('Open access')
    await page.get_by_role('button', name='Sign out').click()
    await expect(page.get_by_role('heading', name='Sign in')).to_be_visible()
    assert [p for p in page.problems if '401' not in p] == []
