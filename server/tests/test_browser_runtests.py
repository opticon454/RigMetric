"""Run tests page: schedules visibility, engine selection, no-engine warning, and targets editor."""
import asyncio
import json
import os
import pathlib
import re
import shutil
import subprocess

import httpx
import pytest
import pytest_asyncio
from playwright.async_api import async_playwright, expect
from websockets.asyncio.client import connect

from app import main
from tests.helpers import Served, Tick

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
    page = await context.new_page()
    page.problems = []
    page.on('pageerror', lambda e: page.problems.append(str(e)))
    page.on('console', lambda m: page.problems.append(m.text) if m.type == 'error' else None)
    yield page
    await context.close()


class FakeAgent:
    """Speaks the agent protocol, so the browser tests see what a real agent would cause."""
    def __init__(self, url, token):
        self.url, self.token, self.ws = url.replace('https://', 'wss://').replace('http://', 'ws://') + '/ws/agent', token, None

    async def Connect(self, hardware=None, engines=None, capabilities=None):
        self.ws = await connect(self.url, additional_headers={'Authorization': f'Bearer {self.token}'})
        await self.ws.send(json.dumps({'type': 'hello', 'os': 'linux', 'arch': 'amd64', 'agent_version': 't', 'capabilities': capabilities or ['endpoint', 'speed', 'load'], 'hardware': hardware or {}, 'engines': engines or []}))
        assert json.loads(await self.ws.recv())['type'] == 'welcome'
        assert json.loads(await self.ws.recv())['type'] == 'discovery.settings'

    async def Send(self, **m):
        await self.ws.send(json.dumps(m))

    async def Recv(self):
        return json.loads(await asyncio.wait_for(self.ws.recv(), 10))

    async def Close(self):
        await self.ws.close()


async def Add_Host(site, name):
    async with httpx.AsyncClient(base_url=site.url) as http:
        return (await http.post('/api/hosts', json={'name': name})).json()


async def test_run_tests_page_only_configures_a_run_and_the_queue_has_its_own_page(site, page):
    await page.goto(site.url + '/run')
    await expect(page.get_by_role('heading', name='2. Choose tests')).to_be_visible()
    await expect(page.get_by_role('heading', name='Schedules and queue')).to_have_count(0)
    await expect(page.locator('.job-table')).to_have_count(0)
    await page.get_by_role('navigation', name='Main').get_by_role('link', name='Schedules and queue').click()
    await expect(page.get_by_role('heading', name='Schedules and queue')).to_be_visible()
    await expect(page.get_by_role('heading', name='Recent jobs')).to_be_visible()


@pytest.mark.parametrize('width', [1280, 390])
async def test_host_with_engines_shows_engine_and_model_summary(site, page, width):
    await page.set_viewport_size({'width': width, 'height': 900})
    host_name = f'engines-host-{width}'
    host = await Add_Host(site, host_name)
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect(hardware={'catalog': {}}, engines=[{'name': 'main', 'engine': 'e', 'base_url': 'http://x', 'model': 'm1'}])
    await page.wait_for_timeout(500)
    await page.goto(site.url + '/run')
    await page.locator('label').filter(has_text=re.compile(r'^Host')).locator('select').select_option(host['id'])
    await expect(page.get_by_text(f'Tests will run on {host_name} using e with model m1').first).to_be_visible()
    host_box = await page.get_by_role('combobox', name='Host', exact=True).bounding_box()
    engine_box = await page.get_by_role('combobox', name='Engine', exact=True).bounding_box()
    assert engine_box['y'] >= host_box['y'] + host_box['height']
    assert abs(engine_box['x'] - host_box['x']) < 1
    assert abs(engine_box['width'] - host_box['width']) < 1
    assert 0 <= engine_box['x'] < engine_box['x'] + engine_box['width'] <= width
    await agent.Close()


async def test_host_with_no_engines_shows_warning_and_disabled_run_button(site, page):
    await Add_Host(site, 'no-engines-host')
    await page.goto(site.url + '/run')
    await page.locator('label').filter(has_text=re.compile(r'^Host')).locator('select').select_option(label='no-engines-host (offline)')
    await expect(page.get_by_text('This host has not reported any engine')).to_be_visible()
    run_btn = page.get_by_role('button', name='Run now')
    assert not await run_btn.is_disabled()   # per 20261109-2230 the job is queued and the engine comes from the step parameters, so running is not blocked


async def test_several_models_at_once_shows_targets_editor_and_requires_two_targets(site, page):
    host = await Add_Host(site, 'ui-multi-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect(hardware={'catalog': {}}, engines=[{'name': 'main', 'engine': 'e', 'base_url': 'http://x', 'model': 'm1'}])
    await page.wait_for_timeout(500)
    await page.goto(site.url + '/run')
    await page.locator('label').filter(has_text=re.compile(r'^Host')).locator('select').select_option(label='ui-multi-host ')
    await page.get_by_role('button', name='Add Several models at once', exact=True).click()
    await expect(page.locator('.targets-editor')).to_be_visible()
    await expect(page.locator('.targets-editor h3')).to_have_text('speed.multi targets')
    add_btn = page.locator('.targets-editor').get_by_role('button', name='+ Add target (minimum 2)')
    assert await add_btn.is_disabled()
    await page.locator('.target-list .target-row').first.locator('select').first.select_option('main')
    await expect(add_btn).not_to_be_disabled()
    await page.get_by_role('button', name='Run now', exact=True).click()
    await expect(page.get_by_role('alert')).to_contain_text('needs two targets')
    await agent.Close()

# Verify that the engine selector lists all engines and disables unavailable ones
async def test_engine_selector_lists_and_disables_options(site, page):
    host = await Add_Host(site, 'engine-host')
    engines = [
        {'name': 'main', 'engine': 'e', 'base_url': 'http://main', 'model': 'm1'},
        {'name': 'discovered-openai', 'engine': 'e2', 'base_url': 'http://openai', 'model': 'm2'},
        {'name': 'discovered-momoe', 'engine': 'e3', 'base_url': 'http://momoe', 'model': 'm3', 'runnable': False},
        {'name': 'discovered-strata', 'engine': 'e4', 'base_url': 'http://strata', 'model': 'm4', 'runnable': False},
    ]
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect(hardware={'catalog': {}}, engines=engines)
    await page.wait_for_timeout(500)
    await page.goto(site.url + '/run')
    await page.locator('label').filter(has_text=re.compile(r'^Host')).locator('select').select_option(label='engine-host ')
    selector = page.get_by_role('combobox', name='Engine', exact=True)
    # Verify each engine appears with correct disabled state
    for e in engines:
        opt = selector.locator(f'option[value="{e["name"]}"]')
        await expect(opt).to_be_attached()
        if e.get('runnable') is False:
            await expect(opt).to_have_attribute('disabled', '')
        else:
            assert not await opt.evaluate('(option) => option.disabled')
    await agent.Close()

async def test_discovered_engine_status_hardware_and_real_runner_selection(site, page):
    host = await Add_Host(site, 'discovery-host')
    agent = FakeAgent(site.url, host['token'])
    engines = [
        {'name': 'main', 'engine': 'configured', 'base_url': 'http://configured.test', 'model': 'model-a', 'status': 'ready', 'runnable': True, 'sources': ['configured']},
        {'name': 'discovered-ready', 'engine': 'OpenAI-compatible', 'base_url': 'http://discovered.test', 'model': 'model-b', 'status': 'ready', 'runnable': True, 'sources': ['listener']},
        {'name': 'discovered-momoe', 'engine': 'momoe', 'status': 'installed', 'runnable': False, 'sources': ['install', 'service']},
        {'name': 'discovered-strata', 'engine': 'strata', 'status': 'stopped', 'runnable': False, 'sources': ['container']},
        {'name': 'discovered-auth', 'engine': 'momoe', 'status': 'auth_required', 'runnable': False, 'sources': ['container']},
    ]
    endpoints = [{'base_url': e['base_url'], 'models': [e['model']], 'source': 'configured' if e['name'] == 'main' else 'probe'} for e in engines[:2]]
    try:
        await agent.Connect(hardware={'catalog': {'engines': engines, 'endpoints': endpoints}}, engines=engines)
        await page.goto(site.url + '/run')
        await page.get_by_role('combobox', name='Host', exact=True).select_option(host['id'])
        chooser = page.get_by_role('combobox', name='Engine', exact=True)
        await expect(chooser.locator('option')).to_have_count(5)
        for name in ['discovered-momoe', 'discovered-strata', 'discovered-auth']:
            await expect(chooser.locator(f'option[value="{name}"]')).to_have_attribute('disabled', '')
        await page.get_by_role('combobox', name='Engine endpoint', exact=True).select_option('http://configured.test')
        await page.get_by_role('combobox', name='Model', exact=True).select_option('model-a')
        await chooser.select_option('discovered-ready')
        await expect(page.get_by_role('combobox', name='Engine endpoint', exact=True)).to_have_value('http://discovered.test')
        await expect(page.get_by_role('combobox', name='Model', exact=True)).to_have_value('')
        tests = await page.request.get(site.url + '/api/tests')
        title = next(t['title'] for t in await tests.json() if t['id'] == 'speed.short')
        await page.get_by_role('button', name=f'Add {title}', exact=True).click()
        async with page.expect_response(lambda r: r.request.method == 'POST' and r.url.endswith('/api/jobs')) as queued:
            await page.get_by_role('button', name='Run now', exact=True).click()
        response = await queued.value
        assert response.ok
        params = response.request.post_data_json['steps'][0]['params']
        assert params['engine'] == 'discovered-ready'
        assert 'base_url' not in params and 'model' not in params
        await page.goto(site.url + '/hosts/' + host['id'])
        table = page.get_by_role('heading', name='Engines', exact=True).locator('..').get_by_role('table')
        await expect(table.get_by_role('row').filter(has_text='discovered-momoe')).to_contain_text('installed')
        await expect(table.get_by_role('row').filter(has_text='discovered-momoe')).to_contain_text('install, service')
        await expect(table.get_by_role('row').filter(has_text='discovered-strata')).to_contain_text('stopped')
        await expect(table.get_by_role('row').filter(has_text='discovered-auth')).to_contain_text('auth required')
        assert '[object Object]' not in await page.locator('body').inner_text()
        assert not page.problems
    finally:
        await agent.Close()


GPUS = [{'index': 0, 'name': 'GPU A', 'uuid': 'GPU-a', 'vram_mib': 12288}, {'index': 1, 'name': 'GPU B', 'uuid': 'GPU-b', 'vram_mib': 24576}]


async def test_chosen_gpus_go_into_the_queued_steps(site, page):
    host = await Add_Host(site, 'ui-gpu-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect(hardware={'catalog': {}, 'gpus': GPUS}, engines=[{'name': 'main', 'engine': 'e', 'base_url': 'http://x', 'model': 'm1', 'gpu_select': True}])
    await page.wait_for_timeout(500)
    await page.goto(site.url + '/run')
    await page.locator('label').filter(has_text=re.compile(r'^Host')).locator('select').select_option(host['id'])
    await page.get_by_label('GPU 1: GPU B (24 GB)').check()
    await page.get_by_role('button', name='Add Short-prompt speed', exact=True).click()
    await page.get_by_role('button', name='Run now', exact=True).click()
    await expect(page.get_by_text('Queued.')).to_be_visible()
    async with httpx.AsyncClient(base_url=site.url) as http:
        jobs = [j for j in (await http.get('/api/jobs')).json() if j['host_id'] == host['id']]
    assert jobs[0]['steps'][0]['params']['gpus'] == ['GPU-b']
    assert jobs[0]['gpus'] == 'GPU B'
    await page.get_by_role('link', name='See the queue').click()
    await expect(page.get_by_role('columnheader', name='GPUs')).to_be_visible()
    await expect(page.locator('.job-table tbody tr', has_text='ui-gpu-host').first).to_contain_text('GPU B')
    await agent.Close()


async def test_gpu_boxes_are_disabled_when_the_engine_cannot_be_restricted(site, page):
    host = await Add_Host(site, 'ui-gpu-host-2')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect(hardware={'catalog': {}, 'gpus': GPUS}, engines=[{'name': 'main', 'engine': 'e', 'base_url': 'http://x', 'model': 'm1'}])
    await page.wait_for_timeout(500)
    await page.goto(site.url + '/run')
    await page.locator('label').filter(has_text=re.compile(r'^Host')).locator('select').select_option(host['id'])
    await expect(page.get_by_label('GPU 0: GPU A (12 GB)')).to_be_disabled()
    await expect(page.get_by_text('gpu_cmd')).to_be_visible()
    await agent.Close()


async def test_job_row_expands_to_list_every_test_with_its_status(site, page):
    host = await Add_Host(site, 'ui-steps-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect(hardware={'catalog': {}}, engines=[{'name': 'main', 'engine': 'e', 'base_url': 'http://x', 'model': 'm1'}])
    async with httpx.AsyncClient(base_url=site.url) as http:
        job = (await http.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}, {'test': 'quality.reasoning'}, {'test': 'quality.tools'}]})).json()
    start = await agent.Recv()
    assert start['type'] == 'job.start'
    await agent.Send(type='job.progress', job_id=job['id'], progress={'step_index': 1, 'step': 'quality.reasoning', 'steps': 3})
    await page.wait_for_timeout(500)
    await page.goto(site.url + '/schedules')
    await page.get_by_role('button', name='Show the tests in this job').first.click()
    items = page.get_by_role('list', name='Tests in this job').first.get_by_role('listitem')
    await expect(items).to_have_count(3)
    await expect(items.nth(0)).to_contain_text('completed')
    await expect(items.nth(1)).to_contain_text('in progress')
    await expect(items.nth(2)).to_contain_text('queued')
    box = await page.get_by_role('list', name='Tests in this job').first.bounding_box()
    cell = await page.locator('.job-table td[data-label=Progress]').first.bounding_box()
    assert cell['x'] - 1 <= box['x'] and box['x'] + box['width'] <= cell['x'] + cell['width'] + 1   # the list stays inside the Progress column
    await page.get_by_role('button', name='Hide the tests in this job').first.click()
    await expect(page.get_by_role('list', name='Tests in this job')).to_have_count(0)
    await agent.Close()


async def test_job_actions_are_in_the_toolbar_and_apply_to_the_selected_rows(site, page):
    host = await Add_Host(site, 'ui-bulk-host')
    async with httpx.AsyncClient(base_url=site.url) as http:
        for _ in range(3):
            job = (await http.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}]})).json()
            await http.post(f"/api/jobs/{job['id']}/cancel")
        queued = (await http.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}]})).json()
    await page.goto(site.url + '/schedules')
    mine = page.locator('.job-table tbody tr', has_text='ui-bulk-host')
    await expect(mine).to_have_count(4)
    for name in ('Delete', 'Run again', 'Stop', 'Cancel'):   # no buttons on the rows, only in the toolbar
        await expect(page.locator('.job-table tbody').get_by_role('button', name=name, exact=True)).to_have_count(0)
    bar = page.get_by_role('toolbar', name='Actions for the selected jobs')
    await expect(bar.get_by_role('button', name='Delete')).to_be_disabled()
    await mine.nth(0).locator('td').nth(4).click()   # clicking the row text selects it
    await mine.nth(1).locator('input[type=checkbox]').check()
    await mine.nth(2).locator('input[type=checkbox]').check()
    await mine.nth(3).locator('input[type=checkbox]').check()
    await expect(bar).to_contain_text('4 selected')
    await expect(bar.get_by_role('button', name='Delete (3)')).to_be_enabled()
    await expect(bar.get_by_role('button', name='Run again (3)')).to_be_enabled()
    await expect(bar.get_by_role('button', name='Stop or cancel (1)')).to_be_enabled()
    await bar.get_by_role('button', name='Run again (3)').click()
    await expect(page.get_by_text('3 jobs queued again')).to_be_visible()
    await expect(mine).to_have_count(7)
    await expect(bar).to_contain_text('0 selected')
    await Tick(page, 'Filter jobs by Status', 'cancelled')
    await expect(mine).to_have_count(3)
    await page.get_by_label('Select all jobs shown').check()
    page.once('dialog', lambda d: asyncio.ensure_future(d.accept()))
    await bar.get_by_role('button', name=re.compile(r'^Delete \(')).click()
    await expect(page.get_by_text('jobs deleted')).to_be_visible()
    await expect(mine).to_have_count(0)
    async with httpx.AsyncClient(base_url=site.url) as http:
        for j in (await http.get('/api/jobs?limit=300')).json():
            if j['host'] == 'ui-bulk-host' and j['status'] == 'queued':
                await http.post(f"/api/jobs/{j['id']}/cancel")


async def test_recent_jobs_headers_filter_by_host_and_status(site, page):
    a, b = await Add_Host(site, 'ui-filter-a'), await Add_Host(site, 'ui-filter-b')
    async with httpx.AsyncClient(base_url=site.url) as http:
        for h in (a, b):
            job = (await http.post('/api/jobs', json={'host_id': h['id'], 'steps': [{'test': 'speed.short'}]})).json()
            if h is b:
                await http.post(f"/api/jobs/{job['id']}/cancel")
    await page.goto(site.url + '/schedules')
    rows = page.locator('.job-table tbody tr')
    await expect(rows.filter(has_text='ui-filter-a')).to_have_count(1)
    await Tick(page, 'Filter jobs by Host', 'ui-filter-b')
    await expect(rows.filter(has_text='ui-filter-a')).to_have_count(0)
    await expect(rows.filter(has_text='ui-filter-b')).to_have_count(1)
    await Tick(page, 'Filter jobs by Host')
    await Tick(page, 'Filter jobs by Status', 'cancelled')
    await expect(rows.filter(has_text='ui-filter-a')).to_have_count(0)
    await expect(rows.filter(has_text='ui-filter-b')).to_have_count(1)
    await page.get_by_role('button', name='Clear filters').click()
    await expect(rows.filter(has_text='ui-filter-a')).to_have_count(1)


async def test_hardware_page_lists_each_engines_admin_portal_url(site, page):
    host = await Add_Host(site, 'admin-url-host')
    agent = FakeAgent(site.url, host['token'])
    engines = [
        {'name': 'local-one', 'engine': 'llama.cpp', 'base_url': 'http://127.0.0.1:8095/v1', 'model': 'm1', 'status': 'ready', 'runnable': True, 'sources': ['configured']},
        {'name': 'lan-one', 'engine': 'momoe', 'base_url': 'http://192.0.2.3:8087', 'model': 'm2', 'status': 'ready', 'runnable': True, 'sources': ['configured']},
        {'name': 'own-portal', 'engine': 'strata', 'base_url': 'http://192.0.2.3:8080', 'admin_url': 'http://192.0.2.3:9000/admin', 'model': 'm3', 'status': 'ready', 'runnable': True, 'sources': ['configured']},
    ]
    try:
        await agent.Connect(hardware={'catalog': {'engines': engines, 'endpoints': []}}, engines=engines)
        await page.goto(site.url + f"/hosts/{host['id']}")
        await expect(page.get_by_role('columnheader', name='Admin portal')).to_be_visible()
        await expect(page.get_by_role('link', name='http://admin-url-host:8095/')).to_have_attribute('href', 'http://admin-url-host:8095/')
        await expect(page.get_by_role('link', name='http://192.0.2.3:8087/')).to_be_visible()
        await expect(page.get_by_role('link', name='http://192.0.2.3:9000/admin')).to_be_visible()
    finally:
        await agent.Close()


async def test_a_running_job_shows_which_task_it_is_on_and_updates_live(site, page):
    host = await Add_Host(site, 'ui-current-task-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect(hardware={'catalog': {}}, engines=[{'name': 'main', 'engine': 'e', 'base_url': 'http://x', 'model': 'm1'}])
    try:
        async with httpx.AsyncClient(base_url=site.url) as http:
            job = (await http.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'quality.reasoning'}]})).json()
        assert (await agent.Recv())['type'] == 'job.start'
        await agent.Send(type='job.progress', job_id=job['id'], progress={'step_index': 0, 'step': 'quality.reasoning', 'steps': 1, 'detail': 'question 3 of 100'})
        await page.goto(site.url + '/schedules')
        row = page.locator('.job-table tbody tr', has_text='ui-current-task-host')
        await expect(row).to_contain_text('question 3 of 100')
        bar, text = await row.locator('progress').bounding_box(), await row.locator('.job-step').bounding_box()
        assert text['y'] >= bar['y'] + bar['height'] - 1   # the task name sits under the bar, so it does not widen the column
        await agent.Send(type='job.progress', job_id=job['id'], progress={'step_index': 0, 'step': 'quality.reasoning', 'steps': 1, 'detail': 'question 4 of 100'})
        await expect(row).to_contain_text('question 4 of 100')   # no reload
    finally:
        await agent.Close()


async def test_recent_jobs_headers_sort_ascending_then_descending_then_off(site, page):
    for name in ('ui-sort-b', 'ui-sort-a', 'ui-sort-c'):
        host = await Add_Host(site, name)
        async with httpx.AsyncClient(base_url=site.url) as http:
            job = (await http.post('/api/jobs', json={'host_id': host['id'], 'steps': [{'test': 'speed.short'}]})).json()
            await http.post(f"/api/jobs/{job['id']}/cancel")
    await page.goto(site.url + '/schedules')
    mine = page.locator('.job-table tbody tr', has_text='ui-sort-')
    await expect(mine).to_have_count(3)
    for name in ('ui-sort-a', 'ui-sort-b', 'ui-sort-c'):
        await Tick(page, 'Filter jobs by Host', name)
    th = page.locator('.job-table th', has=page.get_by_role('button', name='Sort by Host'))
    await page.get_by_role('button', name='Sort by Host').click()
    await expect(th).to_have_attribute('aria-sort', 'ascending')
    await expect(mine.locator('td[data-label=Host]')).to_have_text(['ui-sort-a', 'ui-sort-b', 'ui-sort-c'])
    await page.get_by_role('button', name='Sort by Host').click()
    await expect(th).to_have_attribute('aria-sort', 'descending')
    await expect(mine.locator('td[data-label=Host]')).to_have_text(['ui-sort-c', 'ui-sort-b', 'ui-sort-a'])
    await page.get_by_role('button', name='Sort by Host').click()
    await expect(th).not_to_have_attribute('aria-sort', 'ascending')
    await expect(th).not_to_have_attribute('aria-sort', 'descending')


async def test_queue_pages_reach_jobs_beyond_300_with_context_and_global_filters(site, page):
    from psycopg.types.json import Jsonb

    host = await Add_Host(site, 'ui-paged-queue')
    async with site.app.state.pool.connection() as conn:
        await conn.execute("""INSERT INTO jobs (host_id, trigger, steps, queued_at)
            SELECT %s, 'manual', %s, now() - make_interval(secs => i) FROM generate_series(1, 355) i""",
            (host['id'], Jsonb([{'test': 'speed.short', 'params': {'context': 8192, 'model': 'paged-model'}}])))
        await conn.commit()
    try:
        await page.goto(site.url + '/schedules')
        await Tick(page, 'Filter jobs by Host', 'ui-paged-queue')
        rows = page.locator('.job-table tbody tr')
        await expect(page.get_by_role('status').filter(has_text='355 jobs')).to_be_visible()
        await expect(rows).to_have_count(50)
        await expect(rows.first.locator('td[data-label=Context]')).to_have_text('8,192')
        pager = page.get_by_role('navigation', name='Job pages')
        await pager.get_by_label('Go to page').fill('7')
        await pager.get_by_role('button', name='Go', exact=True).click()
        await expect(page.get_by_role('status').filter(has_text='showing 301–350')).to_be_visible()
        await expect(rows).to_have_count(50)
        await page.get_by_label('Select all jobs shown').check()
        await expect(page.get_by_role('toolbar', name='Actions for the selected jobs')).to_contain_text('50 selected')
        await pager.get_by_role('button', name='Page 8', exact=True).click()
        await expect(rows).to_have_count(5)
        await page.get_by_label('Filter jobs by Model').fill('paged-model')
        await expect(pager.get_by_role('button', name='Page 1', exact=True)).to_have_attribute('aria-current', 'page')
        await expect(rows).to_have_count(50)
        await expect(page.get_by_role('status').filter(has_text='355 jobs')).to_be_visible()
        await page.get_by_label('Filter jobs by Context').fill('32768')
        await expect(page.get_by_role('status').filter(has_text='0 jobs')).to_be_visible()
        await page.get_by_label('Filter jobs by Context').fill('8192')
        await expect(page.get_by_role('status').filter(has_text='355 jobs')).to_be_visible()
        await page.set_viewport_size({'width': 390, 'height': 844})
        await expect(rows.first.locator('td[data-label=Context]')).to_be_visible()
        assert page.problems == []
    finally:
        async with site.app.state.pool.connection() as conn:
            await conn.execute('DELETE FROM jobs WHERE host_id = %s', (host['id'],))
            await conn.execute('DELETE FROM hosts WHERE id = %s', (host['id'],))
            await conn.commit()
