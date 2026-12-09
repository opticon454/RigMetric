"""Global recovery settings and inherited machine overrides in a real browser."""
import json

import httpx
import pytest_asyncio
from playwright.async_api import expect

from app import main
from tests.helpers import Served
from tests.test_browser_hardware import browser, built_web, page


@pytest_asyncio.fixture
async def recovery_site(database_url, pool, tmp_path, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    monkeypatch.setenv('RIGMETRIC_MANAGED_SECRETS_DIR', str(tmp_path / 'secrets'))
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM app_settings WHERE key = 'recovery'")
        await conn.commit()
    app = main.Create_App()
    served = Served(app)
    await served.Start()
    served.app = app
    yield served
    await served.Stop()


async def test_global_connection_is_saved_once_and_token_is_never_shown_again(recovery_site, page):
    site = recovery_site
    async with httpx.AsyncClient(base_url=site.url) as http:
        await http.post('/api/hosts', json={'name': 'global-form-host'})
    await page.goto(site.url + '/settings')
    await expect(page.get_by_role('heading', name='Global recovery settings')).to_be_visible()
    await expect(page.get_by_label('Home Assistant address', exact=True)).to_have_count(1)
    await expect(page.get_by_role('heading', name='global-form-host')).to_have_count(0)
    await expect(page.get_by_text('Token secret name', exact=True)).to_have_count(0)
    token = 'browser-fixture-token-never-display'
    await page.get_by_label('Home Assistant address', exact=True).fill('https://ha.example.test')
    token_input = page.get_by_label('Home Assistant access token', exact=True)
    assert await token_input.get_attribute('type') == 'password'
    await token_input.fill(token)
    await page.get_by_label('Recovery notifications', exact=True).fill('notify.mobile_app_test_phone')
    await page.get_by_role('button', name='Save global recovery settings', exact=True).click()
    await expect(page.get_by_text('Global recovery settings saved.', exact=True)).to_be_visible()
    await expect(token_input).to_have_value('')
    await expect(page.get_by_text('A Home Assistant token is saved.', exact=True)).to_be_visible()
    assert token not in await page.locator('body').inner_text()
    async with httpx.AsyncClient(base_url=site.url) as http:
        saved = (await http.get('/api/settings/recovery')).json()
    assert token not in json.dumps(saved)
    assert saved['home_assistant']['token_present'] is True
    assert saved['home_assistant']['notify'] == 'mobile_app_test_phone'
    await page.reload()
    await expect(page.get_by_label('Home Assistant address', exact=True)).to_have_value('https://ha.example.test')
    await expect(page.get_by_label('Home Assistant access token', exact=True)).to_have_value('')
    await page.route('**/api/settings/recovery/options', lambda route: route.fulfill(json={
        'switches': [{'entity_id': 'switch.browser_test', 'name': 'Browser test plug'}],
        'notifications': [{'service': 'mobile_app_test_phone', 'name': 'Test phone'}],
    }))
    await page.get_by_role('button', name='Load Home Assistant choices', exact=True).click()
    await expect(page.locator('#ha-notify-choices option')).to_have_attribute('value', 'mobile_app_test_phone')
    await expect(page.locator('#global-entity-choices option')).to_have_attribute('value', 'switch.browser_test')
    await page.get_by_label('Remove the saved Home Assistant token', exact=True).check()
    await page.get_by_role('button', name='Save global recovery settings', exact=True).click()
    await expect(page.get_by_text('No Home Assistant token is saved.', exact=True)).to_be_visible()
    assert page.problems == []


async def test_machine_popup_saves_sparse_overrides_and_reset_inherits(recovery_site, page):
    site = recovery_site
    async with httpx.AsyncClient(base_url=site.url) as http:
        assert (await http.put('/api/settings/recovery', json={
            'power': {'enabled': True, 'dry_run': True, 'entity': 'switch.global_plug', 'off_seconds': 12},
            'watchdog': {'down_minutes': 7, 'recover_minutes': 11, 'max_cycles_6h': 4},
        })).status_code == 200
        host = (await http.post('/api/hosts', json={'name': 'popup-recovery-host'})).json()
        assert (await http.patch(f"/api/hosts/{host['id']}/profile", json={
            'power': {'selftest_entity': 'switch.test_led', 'selftest_seconds': 2},
        })).status_code == 200
    await page.goto(site.url + f"/hosts/{host['id']}")
    dialog = page.get_by_role('dialog')
    await expect(dialog).to_be_visible()
    await expect(dialog.get_by_role('heading', name='Recovery settings', exact=True)).to_be_visible()
    entity = dialog.get_by_label('Home Assistant power switch', exact=True)
    await expect(entity).to_have_value('switch.global_plug')
    await expect(entity).to_be_disabled()
    await dialog.get_by_label('Use global setting: Home Assistant power switch', exact=True).uncheck()
    await entity.fill('switch.machine_plug')
    await dialog.get_by_label('Use global setting: Recovery delay (minutes)', exact=True).uncheck()
    delay = dialog.get_by_label('Recovery delay (minutes)', exact=True)
    await delay.fill('9')
    await dialog.get_by_label('Use global setting: Automatic power recovery', exact=True).uncheck()
    await dialog.get_by_label('Automatic power recovery', exact=True).uncheck()
    await dialog.get_by_label('Use global setting: Independent failure check', exact=True).uncheck()
    await dialog.get_by_label('Check the machine independently', exact=True).check()
    await dialog.get_by_label('Failure check address', exact=True).fill('probe.example.test')
    await dialog.get_by_label('Failure check port', exact=True).fill('2222')
    await dialog.get_by_label('Expected reply prefix (optional)', exact=True).fill('SSH-')
    async with httpx.AsyncClient(base_url=site.url) as http:
        await http.patch(f"/api/hosts/{host['id']}/profile", json={'maintenance': True})
    await expect(page.locator('article.host', has_text='popup-recovery-host').get_by_text('maintenance', exact=True)).to_be_visible()
    await expect(entity).to_have_value('switch.machine_plug')
    await expect(delay).to_have_value('9')
    await dialog.get_by_role('button', name='Save machine recovery settings', exact=True).click()
    await expect(dialog.get_by_text('Machine recovery settings saved.', exact=True)).to_be_visible()
    async with httpx.AsyncClient(base_url=site.url) as http:
        saved = next(h for h in (await http.get('/api/hosts')).json() if h['id'] == host['id'])
    assert saved['profile']['power']['enabled'] is False
    assert saved['profile']['power']['entity'] == 'switch.machine_plug'
    assert saved['profile']['power']['selftest_entity'] == 'switch.test_led'
    assert 'dry_run' not in saved['profile']['power']
    assert saved['profile']['watchdog']['down_minutes'] == 9
    assert saved['profile']['watchdog']['probe'] == {'host': 'probe.example.test', 'port': 2222, 'timeout_seconds': 5, 'expect': 'SSH-'}
    await dialog.get_by_role('button', name='Use all global recovery settings', exact=True).click()
    await expect(entity).to_be_disabled()
    await expect(entity).to_have_value('switch.global_plug')
    await dialog.get_by_role('button', name='Save machine recovery settings', exact=True).click()
    await expect(dialog.get_by_text('Machine recovery settings saved.', exact=True)).to_be_visible()
    async with httpx.AsyncClient(base_url=site.url) as http:
        saved = next(h for h in (await http.get('/api/hosts')).json() if h['id'] == host['id'])
    assert saved['profile']['power'] == {'selftest_entity': 'switch.test_led', 'selftest_seconds': 2}
    assert saved['profile']['watchdog'] == {}
    assert saved['effective_recovery']['power']['entity'] == 'switch.global_plug'
    assert saved['effective_recovery']['watchdog']['down_minutes'] == 7
    assert page.problems == []


async def test_failed_global_load_cannot_overwrite_settings(recovery_site, page):
    await page.route('**/api/settings/recovery', lambda route: route.fulfill(status=503, json={'detail': 'Settings temporarily unavailable'}))
    await page.goto(recovery_site.url + '/settings')
    await expect(page.get_by_role('alert')).to_contain_text('Could not load recovery settings: Settings temporarily unavailable')
    await expect(page.get_by_role('button', name='Save global recovery settings', exact=True)).to_have_count(0)


async def test_viewers_can_inspect_hardware_without_recovery_controls(recovery_site, page):
    async with httpx.AsyncClient(base_url=recovery_site.url) as http:
        host = (await http.post('/api/hosts', json={'name': 'viewer-recovery-host'})).json()
    await page.route('**/api/auth/me', lambda route: route.fulfill(json={
        'username': 'reader', 'display_name': 'Reader', 'role': 'viewer', 'via': 'open', 'must_change_password': False,
    }))
    await page.goto(recovery_site.url + f"/hosts/{host['id']}")
    await expect(page.get_by_role('dialog')).to_be_visible()
    await expect(page.get_by_role('dialog').get_by_role('heading', name='Overview', exact=True)).to_be_visible()
    await expect(page.get_by_role('dialog').get_by_role('heading', name='Recovery settings', exact=True)).to_have_count(0)
    assert page.problems == []
