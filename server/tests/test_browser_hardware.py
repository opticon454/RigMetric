"""Hardware cards, embedded details, removal dialog and downloads in real Chromium."""
import asyncio
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
from urllib.parse import urlparse, urlunparse

import httpx
import pytest
import pytest_asyncio
from playwright.async_api import async_playwright, expect
from websockets.asyncio.client import connect

from app import main
from tests.helpers import Add_TestRun, Served

ROOT = pathlib.Path(__file__).resolve().parents[2]
SHOTS = pathlib.Path(os.environ.get('RIGMETRIC_SHOT_DIR', '')) if os.environ.get('RIGMETRIC_SHOT_DIR') else None


@pytest_asyncio.fixture(scope='session', autouse=True)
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
        parsed = urlparse(url)
        ws_scheme = 'wss' if parsed.scheme == 'https' else 'ws'
        self.url = urlunparse((ws_scheme, parsed.netloc, parsed.path, parsed.params, parsed.query, parsed.fragment)) + '/ws/agent'
        self.token = token
        self.ws = None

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
        resp = await http.post('/api/hosts', json={'name': name})
        resp.raise_for_status()
        return resp.json()


async def test_adding_a_host_shows_token_in_its_card_not_in_the_form(site, page):
    await page.goto(site.url + '/hosts')
    await page.get_by_label('Name').fill('token-card-host')
    await page.get_by_role('button', name='Add host').click()
    card = page.locator('article.host', has_text='token-card-host')
    await expect(card).to_be_visible()
    await expect(card.locator('.notice-box')).to_be_visible()
    await expect(card.locator('code.token')).to_contain_text('rml_')
    await expect(page.get_by_text('Added token-card-host.')).to_be_visible()
    form = page.locator('form.panel')
    await expect(form.get_by_label('Name')).to_have_value('')
    await expect(form.locator('.notice-box')).to_have_count(0)


async def test_host_name_opens_detail_with_sections(site, page):
    host = await Add_Host(site, 'hw-detail-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect({
        'cpu': {'model': 'Test CPU', 'cores': 8, 'threads': 16, 'caches': {'l3': '24 MiB'}},
        'os_release': {'PRETTY_NAME': 'Fixture Linux'},
        'catalog': {'models': [{'name': 'fixture-model'}]},
        'memory_total_kib': 33554432,
        'dimms': [
            {'slot': 'DIMM_C0', 'size': '32 GB', 'manufacturer': 'MfgB', 'part_number': 'PN-B', 'configured_speed': '4800 MT/s', 'rated_speed': '5600 MT/s'},
            {'slot': 'DIMM_A0', 'size_mib': 8192, 'manufacturer': 'MfgA', 'part_number': 'PN-A', 'configured_speed_mhz': 3200, 'rated_speed_mhz': 4000},
            {'slot': 'DIMM_B0', 'size_mib': 8192, 'manufacturer': 'MfgA', 'part_number': 'PN-A', 'configured_speed_mhz': 3200}
        ],
        'gpus': [{'index': 0, 'name': 'Test GPU', 'uuid': 'g1', 'vram_mib': 24576}]
    })
    await page.goto(site.url + '/hosts')
    card = page.locator('article.host', has_text='hw-detail-host')
    await expect(card).to_be_visible()
    await expect(card).to_contain_text('1 x 32 GB MfgB PN-B')
    await expect(card).to_contain_text('2 x 8 GB MfgA PN-A')
    await expect(card).to_contain_text('configured 4800 MT/s')
    await expect(card).to_contain_text('Fixture Linux')
    assert '[object Object]' not in await card.inner_text()
    assert 'NaN' not in await card.inner_text() and 'undefined' not in await card.inner_text()
    opener = page.locator('article.host').get_by_role('button', name='hw-detail-host', exact=True)
    await opener.click()
    assert page.url == site.url + '/hosts'
    popup = page.get_by_role('dialog', name='hw-detail-host', exact=True)
    await expect(popup).to_be_visible()
    await expect(popup.get_by_role('button', name='Close', exact=True)).to_be_focused()
    await expect(page.locator('h1', has_text='hw-detail-host')).to_be_visible()
    await expect(page.locator('h2', has_text='Overview')).to_be_visible()
    await expect(page.locator('h2', has_text='CPU')).to_be_visible()
    await expect(page.locator('h2', has_text='Memory')).to_be_visible()
    await expect(page.locator('h2', has_text='GPUs')).to_be_visible()
    await expect(page.locator('details.card summary', has_text='Raw JSON details')).to_be_visible()
    await expect(popup).to_contain_text('24 MiB')
    await expect(popup).to_contain_text('Fixture Linux')
    await expect(popup).to_contain_text('8192 MiB')
    await expect(popup).to_contain_text('3200 MT/s')
    await expect(popup).to_contain_text('4000 MT/s')
    string_dimm = popup.locator('tr', has_text='DIMM_C0')
    await expect(string_dimm).to_contain_text('32 GB')
    await expect(string_dimm).to_contain_text('4800 MT/s')
    await expect(string_dimm).to_contain_text('5600 MT/s')
    await popup.locator('summary', has_text='Raw JSON details').focus()
    await page.keyboard.press('Tab')
    await expect(popup.get_by_role('button', name='Close', exact=True)).to_be_focused()
    await page.keyboard.press('Escape')
    await expect(popup).to_have_count(0)
    await expect(opener).to_be_focused()
    assert page.problems == []
    await agent.Close()


async def test_direct_host_link_opens_embedded_popup_and_close_returns_to_hardware(site, page):
    host = await Add_Host(site, 'direct-popup-host')
    await page.set_viewport_size({'width': 390, 'height': 844})
    await page.goto(site.url + '/hosts/' + host['id'])
    popup = page.get_by_role('dialog', name='direct-popup-host', exact=True)
    await expect(popup).to_be_visible()
    box = await popup.bounding_box()
    assert box['x'] >= 0 and box['x'] + box['width'] <= 390
    await popup.get_by_role('button', name='Close', exact=True).click()
    await expect(popup).to_have_count(0)
    assert page.url == site.url + '/hosts'
    await expect(page.get_by_role('heading', name='Hardware', exact=True)).to_be_visible()
    assert page.problems == []


async def test_missing_host_is_reported_in_a_closable_popup(site, page):
    await page.goto(site.url + '/hosts/00000000-0000-0000-0000-000000000000')
    popup = page.get_by_role('dialog')
    await expect(popup).to_contain_text('This host was not found')
    await page.keyboard.press('Escape')
    await expect(popup).to_have_count(0)
    assert page.url == site.url + '/hosts'
    assert page.problems == []


async def test_host_popup_reports_load_errors_and_can_retry(site, page):
    host = await Add_Host(site, 'retry-popup-host')
    # Stop live resyncs from recovering the fixture before the manual retry.
    await page.route('**/api/events', lambda route: route.fulfill(status=204, content_type='text/event-stream', body=''))
    async def fail_hosts(route):
        await route.fulfill(status=503, content_type='application/json', body='{"detail":"Temporary inventory failure"}')
    await page.route('**/api/hosts', fail_hosts)
    await page.goto(site.url + '/hosts/' + host['id'])
    popup = page.get_by_role('dialog')
    await expect(popup).to_contain_text('Temporary inventory failure')
    await page.unroute('**/api/hosts', fail_hosts)
    async with page.expect_response(lambda response: response.request.method == 'GET' and response.url.endswith('/api/hosts')) as retried:
        await popup.get_by_role('button', name='Retry', exact=True).click()
    assert (await retried.value).status == 200
    await expect(popup).to_have_accessible_name('retry-popup-host')
    await expect(popup.get_by_role('heading', name='Overview', exact=True)).to_be_visible()
    await page.keyboard.press('Escape')
    await expect(popup).to_have_count(0)


async def test_card_shows_memory_modules_no_can_run(site, page):
    host = await Add_Host(site, 'mem-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect({
        'memory_total_kib': 33554432,
        'dimms': [
            {'slot': 'DIMM_A0', 'size_mib': 8192, 'manufacturer': 'MfgA', 'part_number': 'PN-A', 'configured_speed_mhz': 3200},
            {'slot': 'DIMM_B0', 'size_mib': 8192, 'manufacturer': 'MfgA', 'part_number': 'PN-A', 'configured_speed_mhz': 3200}
        ]
    })
    await page.goto(site.url + '/hosts')
    card = page.locator('article.host', has_text='mem-host')
    await expect(card).to_contain_text('32 GB memory in 2 modules')
    text = await card.inner_text()
    assert 'Can run' not in text


async def test_remove_dialog_shows_results_count_and_delete_results(site, page):
    host_a = await Add_Host(site, 'remove-host-a')
    host_b = await Add_Host(site, 'remove-host-b')
    agent_a = FakeAgent(site.url, host_a['token'])
    await agent_a.Connect()
    agent_b = FakeAgent(site.url, host_b['token'])
    await agent_b.Connect()
    pool = site.app.state.pool
    await Add_TestRun(pool, family='run-a', host='remove-host-a', host_id=host_a['id'])
    await Add_TestRun(pool, family='run-b', host='remove-host-b', host_id=host_b['id'])
    await page.goto(site.url + '/hosts')
    card_a = page.locator('article.host', has_text='remove-host-a')
    await card_a.get_by_text('Manage', exact=True).click()   # admin actions sit under Manage
    await card_a.get_by_role('button', name='Remove', exact=True).click()
    await expect(page.get_by_role('dialog')).to_be_visible()
    await expect(page.get_by_text('This host has 1 results')).to_be_visible()
    checkbox = page.get_by_role('dialog').get_by_role('checkbox')
    await expect(checkbox).not_to_be_checked()
    await checkbox.check()
    await page.get_by_role('dialog').get_by_role('button', name='Remove', exact=True).click()
    await page.wait_for_timeout(1000)
    async with httpx.AsyncClient(base_url=site.url) as http:
        runs = (await http.get('/api/runs')).json()
        host_a_runs = [r for r in runs['runs'] if r['host_name'] == 'remove-host-a']
        host_b_runs = [r for r in runs['runs'] if r['host_name'] == 'remove-host-b']
    assert len(host_a_runs) == 0
    assert len(host_b_runs) == 1
    await agent_a.Close()
    await agent_b.Close()


@pytest_asyncio.fixture
async def site_with_downloads(database_url, monkeypatch, tmp_path):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '0.3')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    dl_dir = tmp_path / 'downloads'
    dl_dir.mkdir()
    (dl_dir / 'agent.bin').write_bytes(b'fake agent binary')
    sha = hashlib.sha256(b'fake agent binary').hexdigest()
    (dl_dir / 'SHA256SUMS').write_text(f'{sha}  agent.bin\n')
    monkeypatch.setenv('RIGMETRIC_DOWNLOADS_DIR', str(dl_dir))
    app = main.Create_App()
    served = Served(app)
    await served.Start()
    served.app = app
    yield served
    await served.Stop()


async def test_downloads_table_lists_file(site_with_downloads, page):
    async with httpx.AsyncClient(base_url=site_with_downloads.url) as http:
        downloads = (await http.get('/api/downloads')).json()
    assert len(downloads) == 1
    assert downloads[0]['file'] == 'agent.bin'
    assert downloads[0]['sha256'] == hashlib.sha256(b'fake agent binary').hexdigest()
    assert downloads[0]['size_bytes'] == len(b'fake agent binary')
    assert downloads[0]['os'] == ''
    assert downloads[0]['arch'] == ''


@pytest.mark.parametrize('release, label', [('Fixture Linux', 'Fixture Linux'), ({'NAME': 'Fixture', 'VERSION': '2'}, 'Fixture 2')])
async def test_run_detail_handles_os_release_shapes(site, page, release, label):
    run_id = '00000000-0000-0000-0000-000000000033'
    detail = {'run': {'id': run_id, 'kind': 'speed', 'family': 'fixture', 'quantisation': 'Q4', 'status': 'complete', 'tags': [], 'hardware': {'os_release': release}, 'settings': {}}, 'stats': {}, 'samples': [], 'quality': [], 'host': None, 'outages': []}
    await page.route(f'**/api/runs/{run_id}', lambda route: route.fulfill(json=detail))
    await page.route(f'**/api/runs/{run_id}/telemetry', lambda route: route.fulfill(json={'points': [], 'total': 0}))
    await page.goto(site.url + '/runs/' + run_id)
    await expect(page.get_by_text('OS: ' + label, exact=True)).to_be_visible()
    assert not page.problems
