"""Shared-load runs: badges, filters, detail notice, explore markers, and recommendations toggle."""
import os
import pathlib
import shutil
import subprocess

import pytest
import pytest_asyncio
from playwright.async_api import async_playwright, expect

from app import main
from tests.helpers import Add_TestRun, Served

ROOT = pathlib.Path(__file__).resolve().parents[2]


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
    p = await context.new_page()
    p.problems = []
    p.on('pageerror', lambda e: p.problems.append(str(e)))
    p.on('console', lambda m: p.problems.append(m.text) if m.type == 'error' else None)
    yield p
    await context.close()


async def test_runs_page_shared_badge_and_load_filter(site, page, pool):
    await Add_TestRun(pool, family='sh-fam', quant='Q4', tps=80, host='SH1', tags=('Coding',))
    await Add_TestRun(pool, family='sh-fam', quant='Q4', tps=70, host='SH2', tags=('Coding',),
                      settings={'concurrency': {'group_id': 'grp-a', 'models': 2, 'peers': [{'engine': 'openai', 'model': 'other-model'}]}})
    await page.goto(site.url + '/runs?family=sh-fam')
    await expect(page.locator('tbody tr')).to_have_count(2)
    await expect(page.locator('tbody td span.badge')).to_have_count(1)
    await expect(page.locator('tbody td span.badge')).to_contain_text('shared x2')
    shared_row = page.locator('tbody tr').filter(has=page.locator('span.badge'))
    await expect(shared_row).to_be_visible()
    solo_row = page.locator('tbody tr').filter(has_not=page.locator('span.badge'))
    await expect(solo_row.locator('span.badge')).not_to_be_visible()
    await page.get_by_role('combobox', name='Load').select_option('solo')
    await expect(page.locator('tbody tr')).to_have_count(1)
    await expect(page.locator('tbody tr')).to_contain_text('SH1')
    await page.get_by_role('combobox', name='Load').select_option('shared')
    await expect(page.locator('tbody tr')).to_have_count(1)
    await expect(page.locator('tbody tr')).to_contain_text('SH2')
    await page.get_by_role('combobox', name='Load').select_option('')
    await expect(page.locator('tbody tr')).to_have_count(2)
    assert page.problems == []


async def test_run_detail_shared_load_notice(site, page, pool):
    run_id = await Add_TestRun(pool, family='det-fam', quant='Q4', tps=60, host='SD1', tags=('Coding',),
                                settings={'concurrency': {'group_id': 'grp-b', 'models': 2, 'peers': [{'engine': 'openai', 'model': 'gpt-4'}, {'engine': 'fake', 'model': 'claude'}]}})
    await page.goto(f'{site.url}/runs/{run_id}')
    await expect(page.locator('.notice-box')).to_be_visible()
    await expect(page.locator('.notice-box')).to_contain_text('Shared-load result')
    await expect(page.locator('.notice-box')).to_contain_text('openai/gpt-4')
    await expect(page.locator('.notice-box')).to_contain_text('fake/claude')
    assert page.problems == []


async def test_explore_shared_series_markers(site, page, pool):
    await Add_TestRun(pool, family='exp-fam', quant='Q4', tps=90, host='SE1', tags=('Coding',))
    await Add_TestRun(pool, family='exp-fam', quant='Q4', tps=85, host='SE2', tags=('Coding',),
                      settings={'concurrency': {'group_id': 'grp-c', 'models': 2, 'peers': [{'engine': 'openai', 'model': 'peer-model'}]}})
    await page.goto(site.url + '/explore?mode=model')
    await page.get_by_role('combobox').first.select_option(label='exp-fam')
    await expect(page.locator('li', has_text='(shared)')).to_be_visible()
    await expect(page.locator('text=Dashed lines and rows marked Shared were measured while other models ran')).to_be_visible()
    assert page.problems == []


async def test_recommendations_solo_default_with_toggle(site, page, pool):
    await Add_TestRun(pool, family='rec-fam', quant='Q4', tps=100, host='SR1', tags=('Coding',))
    await Add_TestRun(pool, family='rec-fam', quant='Q4', tps=95, host='SR1', tags=('Coding',),
                      settings={'concurrency': {'group_id': 'grp-d', 'models': 2, 'peers': [{'engine': 'openai', 'model': 'shared-peer'}]}})
    await page.goto(site.url + '/recommendations?host=SR1')
    await expect(page.get_by_role('checkbox', name='Include shared-load runs')).not_to_be_checked()
    await expect(page.locator('p.muted', has_text='Based on solo runs only')).to_be_visible()
    checkbox = page.get_by_role('checkbox', name='Include shared-load runs')
    await checkbox.click()
    await page.wait_for_url('**/recommendations?host=SR1&include_shared=true')
    await expect(page.get_by_text('slower than solo')).to_be_visible()
    assert page.problems == []


async def test_recommendations_gpu_filter_lists_each_card_and_matches_the_exact_set(site, page, pool):
    await Add_TestRun(pool, family='gpu-solo-a', quant='Q4', tps=100, gpu_mode='GPU A')
    await Add_TestRun(pool, family='gpu-solo-b', quant='Q4', tps=90, gpu_mode='GPU B')
    await Add_TestRun(pool, family='gpu-both', quant='Q4', tps=80, gpu_mode='GPU A + GPU B')
    await Add_TestRun(pool, family='gpu-alias-short', quant='Q4', tps=70, gpu_mode='rtx 9999')
    await Add_TestRun(pool, family='gpu-alias-full', quant='Q4', tps=60, gpu_mode='NVIDIA GeForce RTX 9999')
    await page.goto(site.url + '/recommendations?host=H1')
    box = page.locator('details.multi', has_text='GPUs')
    await box.locator('summary').click()
    await expect(box.get_by_label('GPU B')).to_have_count(1)   # each card is listed once; the two-card setup is not an option of its own
    texts = [t.strip() for t in await box.locator('.multi-option').all_inner_texts()]
    assert 'GPU A' in texts and 'GPU B' in texts and 'GPU A + GPU B' not in texts
    await expect(box.get_by_label('9999')).to_have_count(1)   # two spellings of one card are one option, named by the fuller one
    await expect(box.get_by_label('NVIDIA GeForce RTX 9999')).to_have_count(1)
    await box.get_by_label('GPU A').click()   # not check(): the box is controlled by the address, so it settles a moment after the click
    await expect(box.get_by_label('GPU A')).to_be_checked()
    await expect(page.get_by_text('Only tests run on exactly GPU A')).to_be_visible()
    await expect(page.get_by_role('link', name='gpu-solo-a Q4').first).to_be_visible()
    await expect(page.get_by_role('link', name='gpu-solo-b Q4')).to_have_count(0)
    await expect(page.get_by_role('link', name='gpu-both Q4')).to_have_count(0)
    await box.get_by_label('GPU B').click()
    await expect(box.get_by_label('GPU B')).to_be_checked()
    await expect(page.get_by_text('Only tests run on exactly GPU A + GPU B')).to_be_visible()   # several ticked cards: those cards together
    await expect(page.get_by_role('link', name='gpu-both Q4').first).to_be_visible()
    await expect(page.get_by_role('link', name='gpu-solo-a Q4')).to_have_count(0)
    await page.goto(site.url + '/recommendations?host=H1&gpus=GPU+A,GPU+C')
    await expect(page.get_by_text('No speed tests were run on exactly GPU A + GPU C')).to_be_visible()
    assert page.problems == []
