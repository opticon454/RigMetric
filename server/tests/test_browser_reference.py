"""The reference catalogue and real imported evidence in Chromium."""
import pytest_asyncio
from playwright.async_api import expect

from tests.conftest import New_TestDatabase
from tests.test_browser import browser, built_web, page, site
from tests.test_reference_recommendations import reference_results


@pytest_asyncio.fixture
async def database_url():
    # Earlier tests can fill the first Runs page with newer results.
    async with New_TestDatabase() as url:
        yield url


@pytest_asyncio.fixture
async def pool(site):
    return site.app.state.pool


async def test_reference_tasks_show_empty_evidence(site, page):
    await page.goto(site.url + '/recommendations')
    reference = page.locator('section[aria-labelledby="reference-task-heading"]')
    await expect(reference.get_by_text('No measured result', exact=True)).to_have_count(18)
    await expect(reference.get_by_role('heading', name='LocalBench SMB', exact=True)).to_be_visible()
    await expect(reference.get_by_role('heading', name='Local-Bench', exact=True)).to_be_visible()
    assert page.problems == []


async def test_reference_tasks_show_catalogue_without_archived_profiles(site, page, reference_results):
    await page.goto(site.url + '/recommendations')
    smb = page.get_by_role('region', name='LocalBench SMB tasks', exact=True)
    local = page.get_by_role('region', name='Local-Bench tasks', exact=True)
    await expect(smb.get_by_text('No measured result', exact=True)).to_have_count(9)
    await expect(local.get_by_text('No measured result', exact=True)).to_have_count(9)
    await expect(local.get_by_text('Informational, no quality ranking')).to_be_visible()
    await page.set_viewport_size({'width': 390, 'height': 844})
    assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    assert page.problems == []


async def test_archived_reference_keeps_model_identity_in_reports_lists_and_comparisons(site, page, reference_results):
    import json
    from tests.test_reference_recommendations import PANEL

    settings = [json.loads((PANEL / profile / 'Get-RunSettings.json').read_text()) for profile in ('mid', 'large')]
    await page.goto(site.url + '/runs?kind=quality')
    await page.get_by_role('row').filter(has=page.get_by_role('cell', name=settings[0]['model'], exact=True)).first.get_by_role('link').first.click()
    await expect(page.get_by_role('heading', level=1)).to_contain_text(settings[0]['model'])
    await expect(page.get_by_role('heading', name='Quality', exact=True)).to_be_visible()
    await expect(page.locator('pre.code')).to_contain_text('reasoning_budget')
    await expect(page.locator('pre.code')).to_contain_text('selected_gpu')
    await page.goto(site.url + '/runs?kind=quality')
    for measured in settings:
        await expect(page.get_by_role('cell', name=measured['model'], exact=True)).to_have_count(2)
        await page.get_by_role('checkbox', name='Select ' + measured['model'], exact=True).first.check()
    await page.get_by_role('link', name='Compare 2', exact=True).click()
    await expect(page.get_by_role('heading', name='Compare runs', exact=True)).to_be_visible()
    for measured in settings:
        await expect(page.locator('thead').get_by_role('link', name=measured['model'], exact=True)).to_be_visible()
    assert page.problems == []
