"""Cloud settings are explained when disabled, and write-only when enabled."""
import httpx
from playwright.async_api import expect

from tests.test_browser import browser, built_web, page  # noqa: F401
from tests.test_cloud_providers import site, client  # noqa: F401
from tests.test_single_user import BROWSER, PASSWORD


async def test_cloud_tab_explains_why_open_and_development_modes_are_unavailable(site, page, client, monkeypatch):
    from tests.test_cloud_providers import Connect_Cloud
    host, ws, _, _ = await Connect_Cloud(site, client)
    await ws.close()
    for mode in ('open', 'off'):
        monkeypatch.setenv('RIGMETRIC_SHARED_SECRET', 'false')
        monkeypatch.setenv('RIGMETRIC_AUTH', 'off' if mode == 'off' else 'on')
        await page.goto(site.url + '/settings?tab=cloud')
        await expect(page.get_by_role('tab', name='Cloud providers')).to_be_visible()
        await expect(page.get_by_text('Cloud providers are unavailable.')).to_be_visible()
        await expect(page.get_by_role('note').get_by_text('RIGMETRIC_SHARED_SECRET=true', exact=True)).to_be_visible()
        await expect(page.get_by_role('button', name='Add provider', exact=True)).to_have_count(0)
        await page.goto(site.url + '/run')
        await page.get_by_role('combobox', name='Host', exact=False).select_option(host['id'])
        await expect(page.get_by_text('Cloud runs are unavailable.', exact=True)).to_be_visible()
        await expect(page.get_by_role('button', name='Run now', exact=True)).to_be_disabled()
    assert page.problems == []


async def test_cloud_settings_create_prices_and_write_only_keys(site, page):
    async with httpx.AsyncClient(base_url=site.url, headers=BROWSER) as c:
        await c.post('/api/auth/login', json={'password': PASSWORD})
        await page.context.add_cookies([{'name': k, 'value': v, 'url': site.url} for k, v in c.cookies.items()])
    await page.goto(site.url + '/settings?tab=cloud')
    await page.get_by_role('button', name='Add provider', exact=True).click()
    form = page.get_by_role('article', name='New provider')
    await form.get_by_label('Name', exact=True).fill('Browser cloud')
    await form.get_by_label('Base URL', exact=True).fill('https://api.example.test/v1')
    await form.get_by_label('API key', exact=True).fill('example-browser-cloud-key')
    await form.get_by_label('Model id', exact=True).fill('example')
    await form.get_by_label('Display label', exact=True).fill('Example')
    await form.get_by_label('Input price', exact=True).fill('1.25')
    await form.get_by_label('Output price', exact=True).fill('2.50')
    await form.get_by_label('As of', exact=True).fill('2026-11-15')
    await form.get_by_role('button', name='Save provider').click()
    saved = page.get_by_role('article', name='Browser cloud', exact=True)
    await expect(saved.get_by_text('key set.', exact=False)).to_be_visible()
    await expect(saved.get_by_label('API key', exact=True)).to_have_value('')
    assert 'example-browser-cloud-key' not in await page.inner_text('body')
    await saved.get_by_role('button', name='Test connection', exact=True).click()
    await expect(saved.get_by_role('alert')).to_contain_text('no idle cloud agent')
    assert not [e for e in page.problems if '409 (Conflict)' not in e]


async def test_cloud_costs_are_visible_in_run_lists_reports_compare_and_recommendations(site, page):
    from tests.helpers import Add_TestRun
    from psycopg.types.json import Jsonb
    async with httpx.AsyncClient(base_url=site.url, headers=BROWSER) as c:
        await c.post('/api/auth/login', json={'password': PASSWORD})
        await page.context.add_cookies([{'name': k, 'value': v, 'url': site.url} for k, v in c.cookies.items()])
    pool = site.app.state.pool
    run = await Add_TestRun(pool, family='Browser paid model', host='browser-paid', gpu_mode='cloud')
    unknown = await Add_TestRun(pool, family='Browser unknown price', host='browser-paid', gpu_mode='cloud')
    local = await Add_TestRun(pool, family='Browser local', host='browser-local-only')
    async with pool.connection() as conn:
        await conn.execute('UPDATE runs SET summary = summary || %s WHERE id = %s', (Jsonb({'cost': {'usd': '0.125', 'input_tokens': 1000, 'output_tokens': 100}}), run))
        await conn.commit()
    await page.goto(site.url + '/runs?host=browser-paid')
    await expect(page.get_by_role('columnheader', name='Cost (US$)', exact=True)).to_be_visible()
    await expect(page.get_by_text('US$0.125000', exact=True)).to_be_visible()
    await expect(page.get_by_text('no price set', exact=True)).to_be_visible()
    await page.goto(site.url + '/runs/' + str(run))
    await expect(page.get_by_text('Cloud run.', exact=True)).to_be_visible()
    await expect(page.get_by_text('US$0.125000', exact=True)).to_be_visible()
    await page.goto(site.url + '/compare?ids=' + str(run) + ',' + str(local))
    await expect(page.get_by_text('Cost (US$)', exact=True)).to_be_visible()
    await expect(page.get_by_text('US$0.125000', exact=True)).to_be_visible()
    await page.goto(site.url + '/recommendations?view=cost&host=browser-paid')
    await expect(page.get_by_role('heading', name='Cloud cost per run', exact=True)).to_be_visible()
    await expect(page.get_by_text('US$0.125000', exact=True)).to_be_visible()
    await expect(page.get_by_label('cloud', exact=True)).to_have_count(0)
    await page.goto(site.url + '/runs?host=browser-local-only')
    await expect(page.locator('tbody td.lead', has_text='Browser local')).to_be_visible()
    await expect(page.get_by_role('columnheader', name='Cost (US$)', exact=True)).to_have_count(0)
    assert page.problems == []


async def test_a_cloud_run_shows_its_estimate_and_waits_for_confirmation(site, page, client):
    import asyncio
    import json
    from tests.test_cloud_providers import Connect_Cloud, Make_Provider
    provider_id = await Make_Provider(client, models=[{'model': 'browser-model', 'label': 'Browser model', 'input_price': '1', 'output_price': '2'}])
    await client.put('/api/cloud-providers/' + provider_id + '/key', json={'key': 'example-browser-confirmation-key'})
    host, ws, config, keys = await Connect_Cloud(site, client)
    e = next(e for e in config['engines'] if e['provider_id'] == provider_id)
    await ws.send(json.dumps({'type': 'inventory', 'cloud': True, 'capabilities': ['cloud', 'endpoint'], 'hardware': {}, 'engines': [{**e, 'cloud': True}]}))
    try:
        for _ in range(50):
            current = next(h for h in (await client.get('/api/hosts')).json() if h['id'] == host['id'])
            if current['hardware'].get('agent', {}).get('engines'):
                break
            await asyncio.sleep(0.05)
        await page.context.add_cookies([{'name': k, 'value': v, 'url': site.url} for k, v in client.cookies.items()])
        await page.goto(site.url + '/run')
        await expect(page.get_by_role('heading', name='Run tests', exact=True)).to_be_visible()
        await page.get_by_role('combobox', name='Host', exact=False).select_option(host['id'])
        await page.get_by_role('button', name='Add Short-prompt speed', exact=True).click()
        await page.get_by_role('button', name='Run now', exact=True).click()
        review = page.get_by_role('region', name='Cloud cost estimate')
        await expect(review).to_contain_text('US$')
        await expect(review).to_contain_text('Budgets are off')
        assert not [j for j in (await client.get('/api/jobs')).json() if j['host_id'] == host['id']]
        await review.get_by_role('button', name='Confirm paid run').click()
        await expect(page.get_by_text('Queued. It starts as soon as the host is free.', exact=False)).to_be_visible()
        jobs = [j for j in (await client.get('/api/jobs')).json() if j['host_id'] == host['id']]
        assert len(jobs) == 1 and jobs[0]['cloud_confirmed'] is True
        assert page.problems == []
    finally:
        await ws.close()
