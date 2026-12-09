"""Under Hardware, each machine lists its engines and lets an administrator set or remove an API key for each."""
import asyncio
import json

from playwright.async_api import expect

from tests.test_browser import Add_Host, browser, built_web, page, site  # noqa: F401  (fixtures)
from tests.test_browser_runtests import FakeAgent


async def test_engine_api_keys_are_set_and_removed_under_hardware_and_never_shown(site, page, tmp_path, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_MANAGED_SECRETS_DIR', str(tmp_path / 'secrets'))
    host = await Add_Host(site, 'ui-keys-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect(engines=[{'name': 'strata', 'engine': 'strata', 'base_url': 'http://192.0.2.9:8080', 'models': []}])
    await page.goto(site.url + '/hosts')
    card = page.locator('article.host', has_text='ui-keys-host')
    await card.get_by_text('Engine API keys').click()
    row = card.locator('li', has_text='strata')
    await expect(row).to_contain_text('no key')
    await expect(row.get_by_role('button', name='Save key')).to_be_disabled()   # nothing typed yet
    await row.get_by_label('API key for strata').fill('sk-browser-secret')
    await row.get_by_role('button', name='Save key').click()
    await expect(card.get_by_text('Key saved for strata.')).to_be_visible()
    await expect(row).to_contain_text('key set')
    assert 'sk-browser-secret' not in await card.inner_text()   # write-only: the saved key is never shown again
    assert await row.get_by_label('API key for strata').input_value() == ''
    sent = json.loads(await asyncio.wait_for(agent.ws.recv(), 10))
    assert sent == {'type': 'engine.keys', 'keys': {'strata': 'sk-browser-secret'}}   # the connected agent is given it at once
    page.on('dialog', lambda d: asyncio.ensure_future(d.accept()))
    await row.get_by_role('button', name='Remove the key for strata').click()
    await expect(row).to_contain_text('no key')
    assert json.loads(await asyncio.wait_for(agent.ws.recv(), 10)) == {'type': 'engine.keys', 'keys': {}}
    await agent.Close()
    assert page.problems == []


async def test_engine_key_settings_show_one_row_for_all_model_profiles(site, page, tmp_path, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_MANAGED_SECRETS_DIR', str(tmp_path / 'secrets'))
    host = await Add_Host(site, 'ui-profile-keys')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect(engines=[{'name': f'llama.cpp--{m}', 'engine': 'llama.cpp', 'base_url': 'http://example.test:8080'} for m in ('model-a', 'model-b')])
    await page.goto(site.url + '/hosts')
    card = page.locator('article.host', has_text='ui-profile-keys')
    await card.get_by_text('Engine API keys').click()
    await expect(card.locator('.engine-keys form')).to_have_count(1)
    await card.get_by_label('API key for llama.cpp', exact=True).fill('example-shared-key')
    await card.get_by_role('button', name='Save key', exact=True).click()
    await expect(card.get_by_text('Key saved for llama.cpp.', exact=True)).to_be_visible()
    keys = json.loads(await asyncio.wait_for(agent.ws.recv(), 10))['keys']
    assert keys == {n: 'example-shared-key' for n in ('llama.cpp', 'llama.cpp--model-a', 'llama.cpp--model-b')}
    await expect(card.locator('.engine-keys form')).to_have_count(1)
    assert 'example-shared-key' not in await card.inner_text()
    await agent.Close()
    assert page.problems == []
