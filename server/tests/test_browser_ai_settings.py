"""Settings > AI assistant loads nested settings, keeps the saved key across edits and reloads, and removal is deliberate."""
import httpx
from playwright.async_api import expect

from tests.test_browser_ai import built_web, browser, page, site


async def Read_Saved(site):
    async with site.app.state.pool.connection() as conn:
        row = await (await conn.execute("SELECT value FROM app_settings WHERE key = 'ai'")).fetchone()
    return row['value'] if row else {}


async def Open_Ai_Tab(site, page):
    await page.goto(site.url + '/settings?tab=ai')
    await expect(page.get_by_text('AI Assistant Settings')).to_be_visible(timeout=8000)


async def test_saved_settings_load_and_a_blank_key_field_keeps_the_saved_reference(site, page):
    async with httpx.AsyncClient(base_url=site.url) as http:
        result = await http.put('/api/settings/ai', json={
            'enabled': True, 'base_url': 'http://loaded.example.test/v1', 'model': 'first-model',
            'api_key_secret': 'BROWSER_KEY_REF_NEVER_SHOWN', 'system_note': 'be brief', 'max_steps': 4, 'max_mode': 'plan',
        })
        assert result.status_code == 200
    await page.route('**/api/ai/modes', lambda route: route.fulfill(json=['read_only']))
    await Open_Ai_Tab(site, page)
    await expect(page.get_by_label('AI address', exact=True)).to_have_value('http://loaded.example.test/v1')
    await expect(page.get_by_label('Model', exact=True)).to_have_value('first-model')
    await expect(page.get_by_label('System note', exact=True)).to_have_value('be brief')
    await expect(page.get_by_label('Max steps', exact=True)).to_have_value('4')
    await expect(page.get_by_label('Highest permission mode', exact=True)).to_have_value('plan')
    await expect(page.get_by_text('An API key reference is saved.', exact=True)).to_be_visible()
    assert 'BROWSER_KEY_REF_NEVER_SHOWN' not in await page.locator('body').inner_text()
    await page.get_by_role('button', name='Open AI assistant').click()
    await expect(page.locator('#askai-mode-select option')).to_have_text(['read only', 'plan'])
    await page.locator('.askai-drawer').get_by_role('button', name='Close', exact=True).click()
    # Edit an unrelated setting with the key field left blank and save: the saved reference must survive.
    await page.get_by_label('Model', exact=True).fill('second-model')
    await page.get_by_role('button', name='Save', exact=True).click()
    await expect(page.get_by_text('Saved.', exact=True)).to_be_visible()
    saved = await Read_Saved(site)
    assert saved['api_key_secret'] == 'BROWSER_KEY_REF_NEVER_SHOWN' and saved['model'] == 'second-model'
    await page.reload()
    await expect(page.get_by_label('Model', exact=True)).to_have_value('second-model')
    await expect(page.get_by_label('API key secret name', exact=True)).to_have_value('')
    await expect(page.get_by_text('An API key reference is saved.', exact=True)).to_be_visible()
    async with httpx.AsyncClient(base_url=site.url) as http:
        assert 'BROWSER_KEY_REF_NEVER_SHOWN' not in (await http.get('/api/settings/ai')).text
    assert page.problems == []


async def test_typed_replacement_and_removal_are_both_deliberate(site, page):
    async with httpx.AsyncClient(base_url=site.url) as http:
        assert (await http.put('/api/settings/ai', json={
            'enabled': True, 'base_url': 'http://loaded.example.test/v1', 'model': 'm', 'api_key_secret': 'BROWSER_KEY_REF_ONE',
            'system_note': '', 'max_steps': 6, 'max_mode': 'read_only',
        })).status_code == 200
    await Open_Ai_Tab(site, page)
    await page.get_by_label('API key secret name', exact=True).fill('BROWSER_KEY_REF_TWO')
    await page.get_by_role('button', name='Save', exact=True).click()
    await expect(page.get_by_text('Saved.', exact=True)).to_be_visible()
    assert (await Read_Saved(site))['api_key_secret'] == 'BROWSER_KEY_REF_TWO'
    await expect(page.get_by_text('An API key reference is saved.', exact=True)).to_be_visible()
    # Removal needs the explicit control: loading, saving without it, and reloading must all keep the key.
    await page.reload()
    await expect(page.get_by_text('An API key reference is saved.', exact=True)).to_be_visible()
    await page.get_by_role('button', name='Save', exact=True).click()
    await expect(page.get_by_text('Saved.', exact=True)).to_be_visible()
    assert (await Read_Saved(site))['api_key_secret'] == 'BROWSER_KEY_REF_TWO'
    await page.get_by_label('Stop using saved API key', exact=True).check()
    await expect(page.get_by_text('The saved API key will be removed when you save.', exact=True)).to_be_visible()
    await page.get_by_role('button', name='Save', exact=True).click()
    await expect(page.get_by_text('Saved.', exact=True)).to_be_visible()
    await expect(page.get_by_text('No API key reference is saved.', exact=True)).to_be_visible()
    assert (await Read_Saved(site))['api_key_secret'] == ''
    await page.reload()
    await expect(page.get_by_text('No API key reference is saved.', exact=True)).to_be_visible()
    await expect(page.get_by_label('Stop using saved API key', exact=True)).to_have_count(0)
    assert page.problems == []


async def test_failed_load_hides_save_so_defaults_cannot_overwrite_saved_configuration(site, page):
    async with httpx.AsyncClient(base_url=site.url) as http:
        assert (await http.put('/api/settings/ai', json={
            'enabled': True, 'base_url': 'http://saved.example.test/v1', 'model': 'keep-me', 'api_key_secret': 'BROWSER_KEY_REF_SAFE',
            'system_note': '', 'max_steps': 6, 'max_mode': 'read_only',
        })).status_code == 200
    await page.route('**/api/settings/ai', lambda route: route.fulfill(status=503, json={'detail': 'Database temporarily unavailable'}))
    await page.goto(site.url + '/settings?tab=ai')
    await expect(page.get_by_role('alert')).to_contain_text('Could not load AI settings: Database temporarily unavailable')
    await expect(page.get_by_role('button', name='Save', exact=True)).to_have_count(0)
    assert (await Read_Saved(site))['model'] == 'keep-me'
    assert all('503' in message for message in page.problems)
