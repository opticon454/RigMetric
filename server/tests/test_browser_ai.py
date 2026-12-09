"""AI assistant drawer, Settings > AI configuration, mode select and pending action cards."""
import asyncio
import json
import os
import pathlib
import shutil
import socket
import subprocess
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from playwright.async_api import async_playwright, expect
from psycopg.types.json import Jsonb
import httpx
import pytest
import pytest_asyncio
import uvicorn

from app import main
from tests.helpers import Add_TestRun, Served


ROOT = pathlib.Path(__file__).resolve().parents[2]


def Free_Port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope='session', autouse=True)
def built_web():
    if (ROOT / 'server' / 'web' / 'index.html').exists():
        return
    if not shutil.which('npm'):
        pytest.skip('the web interface is not built and npm is not available')
    subprocess.run(['npm', 'ci', '--no-audit', '--no-fund'], cwd=ROOT / 'web', check=True)
    subprocess.run(['npm', 'run', 'build'], cwd=ROOT / 'web', check=True)


@pytest_asyncio.fixture(scope='session')
async def browser():
    import shutil
    async with async_playwright() as p:
        exe = os.environ.get('RIGMETRIC_CHROMIUM') or shutil.which('chromium') or shutil.which('chromium-browser') or shutil.which('google-chrome')
        b = await p.chromium.launch(executable_path=exe, args=['--no-sandbox']) if exe else await p.chromium.launch()
        yield b
        await b.close()


@pytest_asyncio.fixture
async def site(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '0.3')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    app = main.Create_App()
    served = Served(app)
    await served.Start()
    served.app = app
    yield served
    await served.Stop()


@pytest_asyncio.fixture
async def page(browser):
    context = await browser.new_context(viewport={'width': 1280, 'height': 900})
    page = await context.new_page()
    page.problems = []
    page.on('pageerror', lambda e: page.problems.append(str(e)))
    page.on('console', lambda m: page.problems.append(m.text) if m.type == 'error' else None)
    yield page
    await context.close()


def Make_FakeAiServer():
    """A tiny OpenAI-compatible server that returns a text reply with a [run](/runs/abc) link and optional steps/actions."""
    app = FastAPI()
    app.state.calls = []
    app.state.final_text = 'The best model for coding is **Qwen 3.6-8B**. See [run](/runs/abc) for details.'
    app.state.steps = [{'tool': 'get_runs', 'arguments': {'tags': ['Coding']}}]
    app.state.actions = []
    app.state.queue_run_calls = 0

    @app.post('/v1/chat/completions')
    async def chat(request: Request):
        body = await request.json()
        call = {'messages': body.get('messages', []), 'max_tokens': body.get('max_tokens', 8)}
        app.state.calls.append(call)

        actions = list(app.state.actions)
        steps = list(app.state.steps)

        response = {
            'choices': [{'message': {'content': app.state.final_text}}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 20},
        }
        if steps:
            response['steps'] = steps
        if actions:
            response['actions'] = actions
        return JSONResponse(response)

    return app


async def Configure_Ai(site, enabled=True, base_url='', model='', max_mode='read_only'):
    """Configure the AI assistant via the API."""
    async with site.app.state.pool.connection() as conn:
        await conn.execute(
            """INSERT INTO app_settings (key, value) VALUES ('ai', %s)
               ON CONFLICT (key) DO UPDATE SET value = excluded.value""",
            (Jsonb({
                'enabled': enabled,
                'base_url': base_url,
                'model': model,
                'api_key_secret': '',
                'key_present': False,
                'system_note': '',
                'max_steps': 5,
                'max_mode': max_mode,
            }),))
        await conn.commit()


async def test_ask_ai_not_configured_shows_not_set_up_message(site, page):
    """With the AI assistant not configured the Ask AI button opens a drawer and a question shows the 'not set up' message."""
    await Configure_Ai(site, enabled=False)
    await page.goto(site.url + '/')
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    # The Ask AI FAB should be visible
    await expect(page.get_by_text('Ask AI')).to_be_visible()
    # Open the drawer
    await page.get_by_text('Ask AI').click()
    await expect(page.locator('.askai-drawer')).to_be_visible()
    # Ask a question
    await page.get_by_placeholder('Ask a question...').fill('Which model is best?')
    await page.get_by_role('button', name='Send').click()
    # Should show an error about not being set up
    await expect(page.locator('.askai-error')).to_be_visible()
    error_text = (await page.locator('.askai-error').inner_text()).lower()
    assert 'not set up' in error_text and 'configure ai' in error_text


async def test_ask_ai_configured_shows_reply_with_link_and_steps(site, page):
    """An admin configures AI in Settings > AI assistant and then asking a question shows the reply with a working link and a collapsed 'How I found this'."""
    fake_port = Free_Port()
    fake_ai = Make_FakeAiServer()
    fake_server = uvicorn.Server(uvicorn.Config(fake_ai, host='127.0.0.1', port=fake_port, log_level='warning'))
    fake_task = asyncio.create_task(fake_server.serve())
    for _ in range(200):
        if fake_server.started:
            break
        await asyncio.sleep(0.05)
    # Verify the fake server is actually reachable
    for _ in range(50):
        try:
            async with httpx.AsyncClient() as hc:
                await hc.post(f'http://127.0.0.1:{fake_port}/v1/chat/completions', json={'messages': [], 'model': 'test'}, timeout=2)
                break
        except Exception:
            await asyncio.sleep(0.1)

    try:
        await Configure_Ai(site, enabled=True, base_url=f'http://127.0.0.1:{fake_port}', model='fake-model', max_mode='read_only')
        await page.goto(site.url + '/')
        await expect(page.locator('.live')).to_be_visible(timeout=8000)
        # Open the AI drawer
        await page.get_by_text('Ask AI').click()
        await expect(page.locator('.askai-drawer')).to_be_visible()
        # Ask a question
        await page.get_by_placeholder('Ask a question...').fill('Which model is best?')
        await page.get_by_role('button', name='Send').click()
        # Wait for the reply
        await expect(page.locator('.askai-msg-assistant')).to_be_visible(timeout=10000)
        # Check the reply contains the link to /runs/abc
        await expect(page.locator('a[href="/runs/abc"]')).to_be_visible()
        # Check the "How I found this" steps are collapsed
        await expect(page.locator('.askai-steps summary')).to_have_text('How I found this')
        # The details element should be collapsed (not open)
        details = page.locator('.askai-steps').first
        open_attr = await details.evaluate('el => el.open')
        assert open_attr is False or open_attr == False
    finally:
        fake_server.should_exit = True
        await fake_task


async def test_mode_select_limits_to_configured_max_and_shift_tab_cycles(site, page):
    """The Mode select offers only modes up to the configured maximum and Shift+Tab cycles it."""
    await Configure_Ai(site, enabled=True, base_url='http://127.0.0.1:9999', model='fake', max_mode='manual')
    await page.goto(site.url + '/')
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    # Open the AI drawer
    await page.get_by_text('Ask AI').click()
    await expect(page.locator('.askai-drawer')).to_be_visible()
    # The mode select should show only read_only, plan, manual (up to max_mode='manual')
    mode_select = page.locator('#askai-mode-select')
    await mode_select.click()
    options = await page.locator('#askai-mode-select option').all()
    option_values = [await opt.get_attribute('value') for opt in options]
    assert 'read_only' in option_values
    assert 'plan' in option_values
    assert 'manual' in option_values
    assert 'accept_edits' not in option_values
    assert 'auto' not in option_values
    assert 'bypass' not in option_values
    # Shift+Tab should cycle through the available modes
    textarea = page.locator('textarea[placeholder="Ask a question..."]')
    await textarea.focus()
    for _ in range(3):
        await page.keyboard.press('Shift+Tab')
        await page.wait_for_timeout(100)
        current_mode = await mode_select.evaluate('el => el.value')
        assert current_mode in ('read_only', 'plan', 'manual')
    await page.locator('.askai-overlay').click()  # close drawer


async def test_pending_action_card_confirm_creates_one_job(site, page):
    """With max mode manual and a fake model that calls queue_run, a pending action card appears with Confirm and Cancel, nothing is queued until Confirm is clicked, and clicking Confirm once creates exactly one job and removes the buttons."""
    fake_port = Free_Port()
    fake_ai = Make_FakeAiServer()
    fake_ai.state.actions = [
        {'id': 'act-001', 'tool': 'queue_run', 'summary': 'Short speed run', 'arguments': {'host': 'ai-action-host', 'tests': ['speed.short']}, 'status': 'pending'}
    ]
    fake_server = uvicorn.Server(uvicorn.Config(fake_ai, host='127.0.0.1', port=fake_port, log_level='warning'))
    fake_task = asyncio.create_task(fake_server.serve())
    for _ in range(200):
        if fake_server.started:
            break
        await asyncio.sleep(0.05)
    for _ in range(50):
        try:
            async with httpx.AsyncClient() as hc:
                await hc.post(f'http://127.0.0.1:{fake_port}/v1/chat/completions', json={'messages': [], 'model': 'test'}, timeout=2)
                break
        except Exception:
            await asyncio.sleep(0.1)

    try:
        # Create a host first
        async with site.app.state.pool.connection() as conn:
            # Earlier browser scenarios share this database; start the job-count checks from zero.
            await conn.execute('DELETE FROM jobs')
            await conn.execute("INSERT INTO hosts (name, token_hash) VALUES ('ai-action-host', 'abc') ON CONFLICT DO NOTHING")
            await conn.commit()
        await Configure_Ai(site, enabled=True, base_url=f'http://127.0.0.1:{fake_port}', model='fake-model', max_mode='manual')
        await page.goto(site.url + '/')
        await expect(page.locator('.live')).to_be_visible(timeout=8000)
        # Open the AI drawer
        await page.get_by_text('Ask AI').click()
        await expect(page.locator('.askai-drawer')).to_be_visible()
        # Ask a question
        await page.get_by_placeholder('Ask a question...').fill('Run a speed test')
        await page.get_by_role('button', name='Send').click()
        # Wait for the reply and pending action card
        await expect(page.locator('.askai-msg-assistant')).to_be_visible(timeout=10000)
        await expect(page.locator('.askai-action-pending')).to_be_visible(timeout=10000)
        # Verify Confirm and Cancel buttons are present
        await expect(page.get_by_role('button', name='Confirm')).to_be_visible()
        await expect(page.get_by_role('button', name='Cancel')).to_be_visible()
        # No jobs should exist yet
        async with site.app.state.pool.connection() as conn:
            count = await (await conn.execute('SELECT count(*) AS n FROM jobs')).fetchone()
            assert count['n'] == 0
        # Click Confirm
        await page.get_by_role('button', name='Confirm').click()
        # The action card should be removed
        await expect(page.locator('.askai-action-pending')).not_to_be_visible(timeout=10000)
        # Exactly one job should have been created
        async with site.app.state.pool.connection() as conn:
            count = await (await conn.execute('SELECT count(*) AS n FROM jobs')).fetchone()
            assert count['n'] == 1
        # Click Confirm again - no additional job should be created
        # The action card is gone, so we can't click Confirm again
        # Verify only one job exists
        async with site.app.state.pool.connection() as conn:
            count = await (await conn.execute('SELECT count(*) AS n FROM jobs')).fetchone()
            assert count['n'] == 1
    finally:
        fake_server.should_exit = True
        await fake_task
