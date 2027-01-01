"""The web interface in a real Chromium: what a person sees, including live updates without a reload."""
import asyncio
import json
import os
import pathlib
import re
import shutil
import subprocess
import time

import httpx
import pytest
import pytest_asyncio
from playwright.async_api import async_playwright, expect
from websockets.asyncio.client import connect

from app import main
from tests.helpers import Add_TestRun, Served, Tick

ROOT = pathlib.Path(__file__).resolve().parents[2]
SHOTS = pathlib.Path(os.environ.get('RIGMETRIC_SHOT_DIR', '')) if os.environ.get('RIGMETRIC_SHOT_DIR') else None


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
        self.url, self.token, self.ws = url.replace('http', 'ws') + '/ws/agent', token, None

    async def Connect(self, hardware=None):
        self.ws = await connect(self.url, additional_headers={'Authorization': f'Bearer {self.token}'})
        await self.ws.send(json.dumps({'type': 'hello', 'os': 'linux', 'arch': 'amd64', 'agent_version': 't', 'capabilities': ['endpoint', 'speed', 'load'], 'hardware': hardware or {}}))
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


async def Seed_Tradeoff(pool, tag, host):
    for quant, tps, q in [('A', 120, 70), ('B', 90, 88), ('C', 30, 95)]:
        await Add_TestRun(pool, family=f'ui-{tag}', quant=quant, tps=tps, tags=(tag,), vram_mib=12000, host=host)
        await Add_TestRun(pool, kind='quality', family=f'ui-{tag}', quant=quant, tps=None, prompt_tokens=None, scores={'reasoning': q, 'tools': q}, host=host)


async def test_dashboard_shows_the_tradeoff_chart_cards_filters_and_table(site, page):
    await Seed_Tradeoff(site.app.state.pool, 'dash', 'ui-dash-host')
    await page.goto(site.url + '/dashboard?host=ui-dash-host&bucket=9-16 GB')
    await expect(page).to_have_title('RigMetric')
    await expect(page.get_by_role('link', name='RigMetric', exact=True)).to_be_visible()
    await expect(page.get_by_text('Measure every model, engine, and GPU rig.', exact=True)).to_be_visible()
    await expect(page.locator('svg.chart .dot')).to_have_count(3)
    assert await page.locator('svg.chart .dot.on-frontier').count() == 3
    await expect(page.get_by_text('Best quality at 20 tokens/s or more')).to_be_visible()
    await page.get_by_role('button', name='Last 30 days').click()
    assert 'since_days=30' in page.url   # filters live in the address, so a view can be shared
    await page.get_by_role('button', name='Show as table').click()
    await expect(page.locator('table caption.sr')).to_have_text('Models by speed and quality')
    await expect(page.locator('tbody tr', has_text='ui-dash')).to_have_count(3)
    await page.get_by_role('button', name='<=8 GB').click()
    await expect(page.get_by_text('No model has both a speed and a quality result')).to_be_hidden()   # table view stays; chart message only in chart view
    assert page.problems == []


async def test_tradeoff_chart_shows_gpu_results_and_opens_a_run_picker(site, page):
    pool = site.app.state.pool
    model = dict(family='ui-grouped', quant='Q4', host='ui-grouped-machine')
    run_ids = {}
    for gpu, tps, score in [('GPU A', 100, 80), ('GPU B', 103, 83), ('GPU C', 130, 78)]:
        run_ids[gpu] = await Add_TestRun(pool, **model, gpu_mode=gpu, tps=tps)
        await Add_TestRun(pool, **model, kind='quality', gpu_mode=gpu, scores={'reasoning': score, 'tools': score})

    dashboard = site.url + '/dashboard?host=ui-grouped-machine'
    await page.goto(dashboard)
    chart = page.locator('svg.chart')
    await expect(chart.locator('g.dot')).to_have_count(2)
    await expect(chart.locator('g.dot.on-frontier')).to_have_count(2)
    merged = chart.get_by_role('button', name=re.compile('GPU A, GPU B'))
    separate = chart.get_by_role('button', name=re.compile('GPU C'))
    await merged.locator('circle').first.hover()
    tooltip = page.locator('.chart-wrap').get_by_role('status')
    await expect(tooltip).to_contain_text('GPU A: 100.0 tokens/s, quality 80.0, 1 speed run')
    await expect(tooltip).to_contain_text('GPU B: 103.0 tokens/s, quality 83.0, 1 speed run')
    await expect(tooltip).not_to_contain_text('unknown')   # runs without a VRAM figure hide the memory line
    await merged.locator('circle').first.click()
    picker = page.get_by_role('dialog', name='Speed runs for ui-grouped Q4')
    await expect(picker).to_be_visible()
    await expect(picker.get_by_role('button', name='Close')).to_be_focused()
    await expect(picker.get_by_role('link')).to_have_count(2)
    await page.keyboard.press('Tab')
    await expect(picker.get_by_role('link').first).to_be_focused()
    await page.keyboard.press('Escape')
    await expect(picker).to_be_hidden()
    await expect(merged).to_be_focused()
    await page.keyboard.press('Space')
    await expect(picker).to_be_visible()
    await page.keyboard.press('Escape')

    await page.get_by_role('button', name='Show as table').click()
    table = page.get_by_role('table', name='Models by speed and quality')
    await expect(table.get_by_role('columnheader', name='GPU setup')).to_be_visible()
    await expect(table.get_by_role('row', name=re.compile('GPU A.*GPU B'))).to_contain_text('101.5')
    await table.get_by_role('button', name='View 2 runs').click()
    await picker.locator(f'a[href="/runs/{run_ids["GPU B"]}"]').click()
    await expect(page).to_have_url(re.compile(f'/runs/{run_ids["GPU B"]}$'))

    await page.goto(dashboard)
    await separate.locator('circle').first.click()
    await expect(page).to_have_url(re.compile(f'/runs/{run_ids["GPU C"]}$'))
    assert page.problems == []


async def test_dashboard_links_related_quality_and_groups_the_unscored_lanes(site, page):
    pool = site.app.state.pool
    host = 'ui-related-machine'
    for family, tps, percent in [('Direct A', 120, 65), ('Direct B', 100, 75), ('Direct C', 27, 92)]:
        await Add_TestRun(pool, host=host, family=family, gpu_mode='GPU A', tps=tps)
        await Add_TestRun(pool, host=host, family=family, gpu_mode='GPU A', kind='quality', engine='Quality engine',
                          scores={'reasoning': percent, 'tools': percent})
    linked = await Add_TestRun(pool, host=host, family='Linked model', gpu_mode='GPU A', tps=65)
    gpu_source = await Add_TestRun(pool, host=host, family='Linked model', gpu_mode='GPU B', kind='quality',
                                   engine='Quality engine', scores={'reasoning': 86, 'tools': 86.4})
    for tps in (32, 42):
        await Add_TestRun(pool, host=host, family='Earlier version', gpu_mode='GPU A', tps=tps)
    version_source = await Add_TestRun(pool, host=host, family='Earlier version', gpu_mode='GPU A', kind='quality',
                                       scores={'reasoning': 85, 'tools': 85}, summary={'method_id': 'earlier'})
    missing = await Add_TestRun(pool, host=host, family='Untested model', gpu_mode='GPU A', tps=150)

    await page.goto(site.url + '/dashboard?host=ui-related-machine')
    chart = page.locator('svg.chart')
    await expect(chart.locator('g.dot')).to_have_count(6)
    await expect(chart.locator('g.on-frontier')).to_have_count(3)
    await expect(chart.locator('g.related-score polygon')).to_have_count(1)
    await expect(chart.get_by_text('Related quality available (1)')).to_be_visible()
    await expect(chart.get_by_text('No eligible quality tests (1)')).to_be_visible()
    await expect(page.get_by_text('Related quality from another GPU setup')).to_be_visible()

    if SHOTS:
        panel = page.locator('.panel').filter(has=chart)
        await panel.screenshot(path=SHOTS / 'Show-RelatedQuality-Light.png')
        await page.get_by_role('button', name='Toggle theme').click()
        await expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
        await panel.screenshot(path=SHOTS / 'Show-RelatedQuality-Dark.png')

    tooltip = page.locator('.chart-wrap').get_by_role('status')
    direct = chart.get_by_role('button', name=re.compile('Direct A.*quality from Quality engine'))
    await direct.focus()
    await expect(tooltip).to_contain_text('quality from Quality engine')
    linked_dot = chart.get_by_role('button', name=re.compile('Related quality 86.2 from Quality engine on GPU B'))
    await linked_dot.locator('polygon').hover()
    await expect(tooltip).to_contain_text('Related quality 86.2 from Quality engine on GPU B')
    await expect(tooltip.get_by_role('link')).to_have_attribute('href', f'/runs/{gpu_source}')
    earlier = chart.get_by_role('button', name=re.compile('37.0 tokens per second, Quality tested with a different test version, 2 speed runs'))
    await earlier.focus()
    await expect(tooltip.get_by_role('link')).to_have_attribute('href', f'/runs/{version_source}')
    await page.keyboard.press('ArrowDown')
    await expect(tooltip.get_by_role('link')).to_be_focused()
    await earlier.press('Enter')
    picker = page.get_by_role('dialog', name='Speed runs for Earlier version Q4')
    await expect(picker.get_by_role('link')).to_have_count(2)
    await page.keyboard.press('Escape')

    await page.get_by_role('button', name='Show as table').click()
    table = page.get_by_role('table', name='Models by speed and quality')
    await expect(table.get_by_role('row', name=re.compile('Direct A'))).to_contain_text('quality from Quality engine')
    linked_row = table.get_by_role('row', name=re.compile('Linked model'))
    await expect(linked_row.locator(f'a[href="/runs/{gpu_source}"]')).to_be_visible()
    await page.get_by_text('Unscored results (2)', exact=True).click()
    await expect(page.get_by_role('heading', name='Related quality available (1)')).to_be_visible()
    await expect(page.get_by_role('heading', name='Never quality tested on this machine (1)')).to_be_visible()
    related_table = page.get_by_role('table', name='Unscored results with related quality')
    await expect(related_table.locator(f'a[href="/runs/{version_source}"]')).to_be_visible()
    await expect(related_table.get_by_role('button', name='View 2 runs')).to_be_visible()

    await linked_row.locator(f'a[href="/runs/{linked}"]').click()
    heading = page.get_by_role('heading', name='Quality tests for this model')
    await expect(heading).to_be_visible()
    await expect(page.locator(f'a[href="/runs/{gpu_source}"]').first).to_be_visible()
    await expect(page.get_by_role('row', name=re.compile('Quality engine.*GPU B')).first).to_contain_text('engine, GPU setup')
    await page.goto(f'{site.url}/runs/{missing}')
    await expect(page.get_by_text('No eligible quality tests for this model and quantisation on this machine.')).to_be_visible()
    assert page.problems == []


async def test_overlapping_chart_dots_can_each_be_reached(site, page):
    pool = site.app.state.pool
    ids = {}
    for quant, tps, q in [('P', 50.0, 90), ('Q', 50.2, 90.1)]:   # two dots drawn almost on top of each other
        ids[quant] = await Add_TestRun(pool, family='ui-overlap', quant=quant, tps=tps, tags=('ov',), vram_mib=12000, host='ui-overlap-host')
        await Add_TestRun(pool, kind='quality', family='ui-overlap', quant=quant, tps=None, prompt_tokens=None, scores={'reasoning': q, 'tools': q}, host='ui-overlap-host')
    dashboard = site.url + '/dashboard?host=ui-overlap-host'
    chart = page.locator('svg.chart')
    fastest = chart.get_by_role('button', name=re.compile('ui-overlap Q:'))
    slower = chart.get_by_role('button', name=re.compile('ui-overlap P:'))
    await page.goto(dashboard)
    await fastest.focus()
    await page.keyboard.press('Tab')
    await expect(slower).to_be_focused()
    await expect(chart.locator('.dot-focus-ring')).to_be_visible()
    await page.keyboard.press('Enter')
    await expect(page).to_have_url(re.compile(f'/runs/{ids["P"]}$'))
    await page.goto(dashboard)
    await fastest.press('Enter')
    await expect(page).to_have_url(re.compile(f'/runs/{ids["Q"]}$'))
    assert page.problems == []


async def test_a_recommendations_dot_opens_its_own_run_page_and_the_chart_filters_by_machine_model_and_quant(site, page):
    pool = site.app.state.pool
    for quant in ('Q4', 'Q8'):
        await Add_TestRun(pool, family='ui-pick', quant=quant, tps=50.0, tags=('pk',), vram_mib=12000, host='ui-pick-host')
        await Add_TestRun(pool, kind='quality', family='ui-pick', quant=quant, tps=None, prompt_tokens=None, scores={'reasoning': 80, 'tools': 80}, host='ui-pick-host')
    await page.goto(site.url + '/recommendations')
    await expect(page.get_by_text('Measure every model, engine, and GPU rig.', exact=True)).to_be_visible()
    await expect(page.locator('details.multi', has_text='Machine').locator('.multi-value')).to_have_text('All Machines')
    await Tick(page, 'Machine', 'ui-pick-host')
    await Tick(page, 'Model', 'ui-pick')
    await expect(page.locator('svg.chart g.dot')).to_have_count(2)
    await Tick(page, 'Quantisation', 'Q8')
    await expect(page.locator('svg.chart g.dot')).to_have_count(1)
    await page.locator('svg.chart g.dot').click()
    await page.wait_for_url(re.compile(r'/runs/[0-9a-f-]{36}$'))
    assert page.problems == []


async def test_a_filter_takes_several_ticked_values(site, page):
    pool = site.app.state.pool
    for status in ('complete', 'failed', 'interrupted'):
        await Add_TestRun(pool, family=f'ui-multi-{status}', status=status, host='ui-multi-host', identify=False)
    await page.goto(site.url + '/runs?host=ui-multi-host')
    await expect(page.get_by_role('link', name=re.compile(r'\d')).first).to_be_visible()
    await expect(page.locator('tbody tr')).to_have_count(3)
    await Tick(page, 'Status', 'failed', 'interrupted')
    await expect(page.locator('tbody tr')).to_have_count(2)
    await expect(page.locator('details.multi summary', has_text='2 selected')).to_be_visible()
    assert 'status=failed%2Cinterrupted' in page.url or 'status=failed,interrupted' in page.url
    await Tick(page, 'Status')   # Clear
    await expect(page.locator('tbody tr')).to_have_count(3)
    assert page.problems == []


async def test_a_new_model_appears_on_the_chart_without_reloading(site, page):
    pool = site.app.state.pool
    host = await Add_Host(site, 'ui-live-host')
    await Seed_Tradeoff(pool, 'live', 'ui-live-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect()
    await page.goto(site.url + '/dashboard?host=ui-live-host')
    await expect(page.locator('svg.chart .dot')).to_have_count(3)
    await page.evaluate("window.__marker = 'same page'")
    # a quality score and a speed run arrive: the quality row exists already, then the speed run finishes over the agent link
    await Add_TestRun(pool, kind='quality', family='ui-live-new', quant='Z', tps=None, prompt_tokens=None, scores={'reasoning': 60, 'tools': 60}, host='ui-live-host')
    await agent.Send(type='run.start', ref='r', run={'kind': 'speed', 'family': 'ui-live-new', 'quantisation': 'Z',
                                                    'gpu_mode': 'a5000', 'tags': ['live'], 'hardware': {},
                                                    'settings': {'test': 'speed.short', 'fixed_length': True}})
    run_id = (await agent.Recv())['run_id']
    await agent.Send(type='run.samples', run_id=run_id, samples=[{'seq': 0, 'prompt_tokens': 200, 'decode_tps': 50.0, 'latency_ms': 900, 'ttft_ms': 100}])
    await agent.Send(type='run.finish', run_id=run_id, status='complete')
    await expect(page.locator('svg.chart .dot')).to_have_count(4, timeout=8000)
    assert await page.evaluate('window.__marker') == 'same page'   # the page was never reloaded
    await agent.Close()


async def test_run_detail_updates_live_and_pause_holds_back_changes(site, page):
    host = await Add_Host(site, 'ui-detail-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect()
    await agent.Send(type='run.start', ref='r', run={'kind': 'speed', 'family': 'ui-detail', 'quantisation': 'Q4', 'gpu_mode': 'a5000', 'tags': ['Coding']})
    run_id = (await agent.Recv())['run_id']

    def sample(i):
        return {'seq': i, 'prompt_tokens': 256, 'output_tokens': 64, 'ttft_ms': 100 + i, 'latency_ms': 1000 + i, 'prefill_tps': 600, 'decode_tps': 200 + i}
    await agent.Send(type='run.samples', run_id=run_id, samples=[sample(0), sample(1)])
    await page.goto(f'{site.url}/runs/{run_id}')
    await expect(page.get_by_role('heading', name='Statistics over 2 requests')).to_be_visible()
    await expect(page.locator('.status.running').first).to_be_visible()
    await agent.Send(type='run.samples', run_id=run_id, samples=[sample(2), sample(3)])
    await expect(page.get_by_role('heading', name='Statistics over 4 requests')).to_be_visible(timeout=8000)
    # pausing holds back changes; resuming applies them
    await page.get_by_role('button', name='Pause').click()
    await expect(page.locator('.live')).to_contain_text('Paused')
    await agent.Send(type='run.samples', run_id=run_id, samples=[sample(4)])
    await agent.Send(type='run.finish', run_id=run_id, status='complete')
    await page.wait_for_timeout(2000)
    await expect(page.get_by_role('heading', name='Statistics over 4 requests')).to_be_visible()
    await expect(page.locator('.live')).to_contain_text('waiting')
    await page.get_by_role('button', name='Resume').click()
    await expect(page.get_by_role('heading', name='Statistics over 5 requests')).to_be_visible(timeout=8000)
    await expect(page.locator('h1 .status.complete')).to_be_visible()
    row = page.locator('table.stats tr', has_text='Time to first token (ms)')
    await expect(row.locator('td').nth(6)).to_have_text('102.00')   # p50 of 100..104
    await agent.Close()


async def test_host_card_goes_online_and_shows_hardware_live(site, page):
    host = await Add_Host(site, 'ui-hw-host')
    await page.goto(site.url + '/hosts')
    card = page.locator('article.host', has_text='ui-hw-host')
    await expect(card.locator('.status.failed')).to_have_text('offline')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect({'gpus': [{'index': 0, 'name': 'NVIDIA RTX A5000', 'uuid': 'u1', 'vram_mib': 24564, 'driver': '615.71'}], 'cpu': {'model': 'Test CPU', 'threads': 32}})
    await expect(card.locator('.status.complete')).to_have_text('online', timeout=8000)
    await expect(card).to_contain_text('NVIDIA RTX A5000, 24 GB')
    await expect(card).to_contain_text('No Docker. Tests that require a scoring sandbox are unavailable.')   # an honest limit, not a silent gap
    await agent.Send(type='telemetry', samples=[{'ts': time.time(), 'device': 'gpu0', 'metric': 'power_w', 'value': 181.2}])
    await expect(page.locator('ul.gauges')).to_contain_text('GPU 0 power 181 W', timeout=8000)
    switch = card.get_by_role('switch', name='Maintenance mode')   # a clear on/off switch near the top of the card, not buried among the buttons
    await expect(card.locator('.maint-toggle')).to_contain_text('off')
    await switch.check()
    await expect(card.locator('.status.skipped')).to_have_text('maintenance')
    await expect(card.locator('.maint-toggle')).to_contain_text('No new jobs start')
    await switch.uncheck()
    await expect(card.locator('.status.skipped')).to_have_count(0)
    await switch.check()
    await agent.Close()
    await expect(card.locator('.status.failed').first).to_have_text('offline', timeout=8000)


async def test_building_a_plan_reorders_by_keyboard_and_queues_a_job(site, page):
    host = await Add_Host(site, 'ui-plan-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect()
    await page.goto(site.url + '/run')
    for title in ('Short-prompt speed', 'Reasoning', 'Cold start'):
        await page.get_by_role('button', name=f'Add {title}', exact=True).click()
    order = lambda: page.locator('ol.steps > li .step-head strong').all_text_contents()
    assert [t.split('. ', 1)[1] for t in await order()] == ['Short-prompt speed', 'Reasoning', 'Cold start']
    handle = page.locator('ol.steps > li').nth(2).locator('button.handle')
    await handle.focus()
    for key in ('Space', 'ArrowUp', 'ArrowUp', 'Space'):   # pick up, move up twice, drop; dnd-kit needs a frame between presses
        await page.keyboard.press(key)
        await page.wait_for_timeout(250)
    await expect(page.locator('ol.steps > li').first.locator('strong')).to_contain_text('Cold start')   # dragged to the front with the keyboard
    await page.locator('ol.steps > li').nth(2).get_by_label('Move up').click()
    assert [t.split('. ', 1)[1] for t in await order()] == ['Cold start', 'Reasoning', 'Short-prompt speed']
    # invalid parameters are reported, not sent
    area = page.locator('ol.steps > li').first.locator('textarea')
    await area.fill('{not json')
    await expect(page.locator('ol.steps > li').first).to_contain_text('Not valid JSON')
    await page.get_by_role('button', name='Run now').click()
    await expect(page.get_by_role('alert')).to_contain_text('not valid JSON')
    await area.fill('{"repeats": 1}')
    await page.locator('label').filter(has_text=re.compile(r'^Host')).locator('select').select_option(label='ui-plan-host ')
    await page.get_by_role('button', name='Run now').click()
    await expect(page.get_by_text('Queued. It starts as soon as the host is free.')).to_be_visible()
    start = await agent.Recv()
    assert start['type'] == 'job.start' and [s['test'] for s in start['steps']] == ['load.coldstart', 'quality.reasoning', 'speed.short']   # the order on screen is the order sent
    await page.get_by_role('link', name='See the queue').click()
    await expect(page.locator('table tr', has_text='ui-plan-host').locator('.status.running')).to_be_visible(timeout=8000)
    await agent.Send(type='job.finish', job_id=start['job_id'], status='done')
    await expect(page.locator('table tr', has_text='ui-plan-host').locator('.status.done')).to_be_visible(timeout=8000)
    await agent.Close()


async def test_schedule_from_the_ui_computes_the_next_run(site, page):
    await Add_Host(site, 'ui-sched-host')
    await page.goto(site.url + '/run')
    await page.get_by_role('button', name='Add Short-prompt speed').click()
    await page.get_by_label('Plan name').fill('nightly')
    await page.locator('label').filter(has_text=re.compile(r'^Host')).locator('select').select_option(label='ui-sched-host (offline)')
    await page.get_by_label('When').select_option('cron')
    await page.get_by_role('button', name='Create schedule').click()
    await expect(page.get_by_text('Scheduled.')).to_be_visible()
    await page.goto(site.url + '/schedules')
    row = page.locator('table tr', has_text='nightly')
    await expect(row).to_contain_text('0 2 * * * (Australia/Perth)')
    await row.get_by_label('Enable schedule for nightly').uncheck()
    await expect(row.get_by_label('Enable schedule for nightly')).not_to_be_checked()


async def test_runs_table_filters_sorts_exports_and_compares(site, page):
    pool = site.app.state.pool
    await Add_TestRun(pool, family='rt-alpha', quant='Q4', tps=40, host='RT1', tags=('Coding',))
    await Add_TestRun(pool, family='rt-beta', quant='Q8', tps=90, host='RT2', tags=('Reasoning',))
    await page.goto(site.url + '/runs?family=rt-alpha,rt-beta&sort=family&dir=asc')
    await expect(page.locator('tbody tr')).to_have_count(2)
    assert (await page.locator('tbody tr').first.inner_text()).count('rt-alpha') == 1
    await page.get_by_label('Search').fill('rt-beta')
    await expect(page.locator('tbody tr')).to_have_count(1)
    href = await page.get_by_role('link', name='Export CSV').get_attribute('href')
    assert href.startswith('/api/export/runs.csv') and 'q=rt-beta' in href   # the export follows the current filter
    await page.get_by_role('button', name='Clear filters').click()
    await page.goto(site.url + '/runs?family=rt-alpha,rt-beta')
    await page.get_by_label('Select rt-alpha Q4').check()
    await page.get_by_label('Select rt-beta Q8').check()
    await page.get_by_role('link', name='Compare 2').click()
    await expect(page.get_by_role('heading', name='Compare runs')).to_be_visible()
    await expect(page.locator('td.best')).to_have_count(0)   # no raw samples, so no per-request winner is claimed
    assert page.problems == []


async def test_setup_sign_in_roles_and_people_in_a_real_browser(site, page, monkeypatch):
    monkeypatch.delenv('RIGMETRIC_AUTH', raising=False)
    async with site.app.state.pool.connection() as conn:
        await conn.execute('TRUNCATE users CASCADE')
        await conn.commit()
    password = 'a long enough passphrase'
    await page.goto(site.url + '/')
    await expect(page.get_by_role('heading', name='First-time setup')).to_be_visible()
    await expect(page.locator('.auth-brand').get_by_role('img', name='RigMetric')).to_be_visible()
    await expect(page.get_by_text('Measure every model, engine, and GPU rig.', exact=True)).to_be_visible()
    await expect(page.get_by_label('Setup token')).to_have_count(0)   # no token: the first visitor creates the administrator
    await page.get_by_label('Username').fill('owner')
    await page.get_by_label('Password').fill('short')
    await page.get_by_role('button', name='Create administrator').click()
    await expect(page.get_by_role('alert')).to_contain_text('at least 12 characters')
    await page.get_by_label('Password').fill(password)
    await page.get_by_role('button', name='Create administrator').click()
    await expect(page.locator('.live')).to_contain_text('Live', timeout=8000)   # signed in, and the event stream works with the cookie
    await expect(page.locator('.usermenu')).to_contain_text('owner')
    await expect(page.get_by_role('link', name='People')).to_be_visible()
    # the administrator adds a viewer
    await page.get_by_role('link', name='People').click()
    await page.get_by_label('Username', exact=True).fill('reader')
    await page.get_by_label('Temporary password').fill('temporary passphrase 1')
    await page.get_by_role('button', name='Create').click()
    await expect(page.get_by_text('Created reader.')).to_be_visible()
    await page.get_by_role('button', name='Sign out').click()
    await expect(page.get_by_role('heading', name='Sign in')).to_be_visible()
    # wrong password is refused with one message
    await page.get_by_label('Username').fill('reader')
    await page.get_by_label('Password').fill('not the right one')
    await page.get_by_role('button', name='Sign in').click()
    await expect(page.get_by_role('alert')).to_contain_text('wrong username or password')
    # the viewer must choose their own password first, then sees a read-only interface
    await page.get_by_label('Password').fill('temporary passphrase 1')
    await page.get_by_role('button', name='Sign in').click()
    await expect(page.get_by_text('Your password was set by an administrator')).to_be_visible()
    await page.get_by_label('Current password').fill('temporary passphrase 1')
    await page.get_by_label('New password (at least 12 characters)').fill('reader chosen passphrase')
    await page.get_by_label('New password again').fill('reader chosen passphrase')
    await page.get_by_role('button', name='Change password').click()
    await expect(page.locator('.usermenu')).to_contain_text('viewer', timeout=8000)   # a forced change drops straight into the interface
    await page.goto(site.url + '/')
    await expect(page.locator('.usermenu')).to_contain_text('viewer')
    await expect(page.get_by_role('link', name='Run tests')).to_have_count(0)
    await expect(page.get_by_role('link', name='People')).to_have_count(0)
    await page.goto(site.url + '/users')
    await expect(page.get_by_text('This needs the admin role.')).to_be_visible()
    # a personal API token can be created and is shown once
    await page.get_by_role('link', name='reader').click() if await page.get_by_role('link', name='reader').count() else await page.goto(site.url + '/account')
    await page.get_by_label('Name').fill('my script')
    await page.get_by_role('button', name='Create token').click()
    await expect(page.locator('code.token')).to_contain_text('rmu_')
    await page.reload()
    await expect(page.locator('code.token')).to_have_count(0)
    await expect(page.get_by_role('cell', name='my script', exact=True)).to_be_visible()
    await expect(page.get_by_role('cell', name='Only what I created', exact=True)).to_be_visible()   # a viewer's token controls only what they created
    await expect(page.get_by_role('button', name='Reset my script')).to_be_visible()


async def test_event_stream_reconnects_after_a_server_restart(site, page, database_url):
    host = await Add_Host(site, 'ui-restart-host')
    await page.goto(site.url + '/hosts')
    await expect(page.locator('.live')).to_contain_text('Live', timeout=8000)
    await site.Stop()
    await expect(page.locator('.live')).to_contain_text('Reconnecting', timeout=10000)
    app = main.Create_App()
    site.app = app
    site.__init__(app, site.port)
    await site.Start()
    await expect(page.locator('.live')).to_contain_text('Live', timeout=20000)
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect()
    await expect(page.locator('article.host', has_text='ui-restart-host').locator('.status.complete')).to_have_text('online', timeout=10000)
    await agent.Close()


@pytest.mark.parametrize('path', ['/', '/runs', '/explore', '/recommendations', '/run', '/standings', '/schedules', '/hosts', '/stability', '/docs', '/docs/dashboards'])
async def test_pages_fit_a_phone_without_sideways_scrolling_of_the_page(site, browser, path):
    if path == '/run':
        async with httpx.AsyncClient(base_url=site.url) as client:
            plan = await client.post('/api/plans', json={
                'name': 'MMLU-Pro full comparison across all 14 categories on finalist models',
                'steps': [{'test': 'quality.mmlupro', 'params': {'sample': 'full'}}],
                'template': True,
            })
            assert plan.status_code == 201
    context = await browser.new_context(viewport={'width': 390, 'height': 800})
    page = await context.new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    await page.goto(site.url + path)
    await expect(page.locator('h1').first).to_be_visible()   # the event stream keeps the network busy, so networkidle never arrives
    if path == '/run':
        await expect(page.get_by_label('Test template')).to_be_visible()
        await expect(page.get_by_role('heading', name='Public benchmarks')).to_be_visible()
    if path == '/standings':
        await expect(page.get_by_role('heading', name=re.compile('MMLU-Pro'))).to_be_visible()
    await page.wait_for_timeout(400)
    assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1'), f'{path} scrolls sideways'
    assert errors == []
    await context.close()


@pytest.mark.parametrize('path', ['/runs', '/recommendations'])
async def test_quantisation_filter_selects_several_values_clears_and_survives_reload(site, page, path):
    pool = site.app.state.pool
    for quant, speed in [('UI-Q4', 40), ('UI-Q8', 80)]:
        await Add_TestRun(pool, family='ui-quant-filter', quant=quant, tps=speed, tags=('UI quant filter',), vram_mib=12000)
        await Add_TestRun(pool, kind='quality', family='ui-quant-filter', quant=quant, tps=None,
                          scores={'reasoning': speed, 'tools': speed}, tags=('UI quant filter',))
    await page.goto(site.url + path + '?family=ui-quant-filter')
    rows = page.locator('tbody tr') if path == '/runs' else page.get_by_role('row').filter(has=page.get_by_role('cell', name='UI quant filter', exact=True))
    await Tick(page, 'Quantisation', 'UI-Q4')
    assert 'quantisation=UI-Q4' in page.url
    if path == '/runs':
        await expect(rows).to_have_count(2)
        await expect(rows.first).to_contain_text('UI-Q4')
    else:
        await expect(rows).to_contain_text('UI-Q4')
        await expect(rows).not_to_contain_text('UI-Q8')
        await expect(page.locator('svg.chart g.dot')).to_have_count(1)
    await page.reload()
    await expect(page.locator('details.multi summary', has_text='Quantisation')).to_contain_text('UI-Q4')
    await Tick(page, 'Quantisation', 'UI-Q8')
    if path == '/runs':
        await expect(rows).to_have_count(4)
    else:
        await expect(rows).to_contain_text('UI-Q8')
        await expect(page.locator('svg.chart g.dot')).to_have_count(2)
    await Tick(page, 'Quantisation')
    assert 'quantisation=' not in page.url
    if path == '/runs':
        await expect(rows).to_have_count(4)
    else:
        await expect(page.locator('svg.chart g.dot')).to_have_count(2)
        await expect(rows).to_contain_text('UI-Q8')
        await Tick(page, 'Quantisation', 'UI-Q4')
        await page.get_by_role('button', name='Reset filters').click()
        await expect(page.locator('details.multi summary', has_text='Quantisation')).to_contain_text('All')
        assert 'quantisation=' not in page.url
    assert page.problems == []


async def test_docs_page_links_between_documents(site, page):
    await page.goto(site.url + '/stability')
    await page.get_by_role('link', name='More about outages and power cycling').click()
    await expect(page.get_by_role('heading', name='What the Stability page is for')).to_be_visible()
    await page.get_by_role('link', name='All documentation').click()
    await page.get_by_role('link', name='Dashboards', exact=True).click()
    await page.wait_for_url('**/docs/dashboards')
    assert page.problems == []


async def test_template_is_saved_picked_and_removed(site, page):
    await page.goto(site.url + '/run')
    await page.get_by_role('button', name='Add all standard tests').click()
    count = await page.locator('ol.steps > li').count()
    await page.get_by_label('Template name').fill('UI template')
    await page.get_by_role('button', name='Save as template').click()
    await expect(page.get_by_text('Saved the template')).to_be_visible()
    await page.reload()
    await page.get_by_label('Test template').select_option(label='UI template')
    await expect(page.locator('ol.steps > li')).to_have_count(count)
    page.on('dialog', lambda d: d.accept())
    await page.goto(site.url + '/settings?tab=templates')
    await page.get_by_role('button', name='Remove template UI template').click()
    await expect(page.get_by_role('button', name='Remove template UI template')).to_have_count(0)
