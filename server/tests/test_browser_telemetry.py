import asyncio

from playwright.async_api import expect

from tests.helpers import Add_TestRun, Add_TestTelemetry
from tests.test_browser_runtests import Add_Host, FakeAgent, site, page, browser, built_web  # noqa: F401


async def test_telemetry_detail_comparison_and_speed_badge(site, page):
    pool = site.app.state.pool
    old = await Add_TestRun(pool, family='sensor-old', gpu_mode='GB10')
    new = await Add_TestRun(pool, family='sensor-new', gpu_mode='GB10')
    await Add_TestTelemetry(pool, old, [('gpu0', 'clock_sm_mhz', 1600), ('cpu', 'package_power_w', 35)])
    await Add_TestTelemetry(pool, new, [('gpu0', 'clock_sm_mhz', 1500), ('gpu0', 'fan_pct', 40), ('gpu0', 'temp_c', 65),
                                       ('gpu0', 'throttle_reasons', 0x04), ('cpu', 'fan_rpm', 900),
                                       ('cpu', 'package_temp_c', 66.5)])
    await page.goto(site.url + '/runs?q=sensor-')
    await expect(page.locator('tbody tr', has_text='sensor-new').get_by_text('throttled')).to_be_visible()
    await expect(page.locator('tbody tr', has_text='sensor-old').get_by_text('throttled')).to_have_count(0)
    await page.goto(f'{site.url}/runs/{new}')
    await expect(page.get_by_role('heading', name='Telemetry summary')).to_be_visible()
    await expect(page.get_by_role('heading', level=1).get_by_text('throttled')).to_be_visible()
    await expect(page.get_by_text('CPU highest fan speed', exact=True)).to_be_visible()
    await expect(page.get_by_text('900 RPM', exact=True).first).to_be_visible()
    await expect(page.get_by_text('66.5 °C', exact=True)).to_be_visible()
    await expect(page.get_by_role('heading', name='CPU package temperature (°C)', exact=True)).to_be_visible()
    await expect(page.get_by_role('img', name='°C chart', exact=True)).to_have_count(2)
    await expect(page.get_by_text('not available on this hardware', exact=True)).to_be_visible()
    await page.goto(f'{site.url}/compare?ids={old},{new}')
    await expect(page.get_by_role('row', name='CPU median package power 35.0 W not available on this hardware')).to_be_visible()
    await expect(page.get_by_role('row', name='CPU highest package temperature n/a 66.5 °C')).to_be_visible()
    await expect(page.get_by_role('row', name='GPU 0 median core clock 1,600 MHz 1,500 MHz')).to_be_visible()
    await expect(page.get_by_role('row', name='GPU 0 median fan speed n/a 40%')).to_be_visible()
    await expect(page.get_by_role('row', name='GPU 0 throttling n/a Power cap')).to_be_visible()
    await expect(page.get_by_text('GPU throttling recorded in this run.', exact=True)).to_be_visible()
    assert page.problems == []


async def test_throttle_badges_appear_live_and_survive_a_pending_list_response(site, page):
    host = await Add_Host(site, 'live-throttle-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect()
    captured, release = asyncio.Event(), asyncio.Event()

    async def Hold_RunsResponse(route):
        response = await route.fetch()
        captured.set()
        await release.wait()
        await route.fulfill(response=response)

    try:
        await agent.Send(type='run.start', ref='quality', run={
            'kind': 'quality', 'family': 'live-throttle-quality', 'settings': {'gpus': {'indexes': [0]}},
        })
        run_id = (await agent.Recv())['run_id']
        await Add_TestRun(site.app.state.pool, family='live-throttle-other')
        await page.goto(site.url + '/runs?q=live-throttle')
        detail = await page.context.new_page()
        await detail.goto(f'{site.url}/runs/{run_id}')
        row = page.locator('tbody tr', has_text='live-throttle-quality')
        other = page.locator('tbody tr', has_text='live-throttle-other')
        heading = detail.get_by_role('heading', level=1)
        await expect(heading.get_by_text('running', exact=True)).to_be_visible()
        await expect(other).to_be_visible()
        for tab in (page, detail):
            await expect(tab.get_by_role('status').get_by_text('Live', exact=True)).to_be_visible()

        await page.route('**/api/runs?*', Hold_RunsResponse)
        await page.get_by_role('searchbox', name='Search').fill('live-throttle-quality')
        await asyncio.wait_for(captured.wait(), timeout=5)
        await agent.Send(type='telemetry', run_id=run_id, samples=[
            {'device': 'gpu0', 'metric': 'throttle_reasons', 'value': 0x04},
        ])
        await expect(row.get_by_text('throttled', exact=True)).to_be_visible()
        await expect(heading.get_by_text('throttled', exact=True)).to_be_visible()
        await expect(detail.get_by_text('Power cap', exact=True)).to_be_visible()
        release.set()
        await expect(other).to_have_count(0)
        await expect(row.get_by_text('throttled', exact=True)).to_be_visible()
    finally:
        release.set()
        await agent.Close()
