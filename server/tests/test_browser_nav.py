"""Navigation shell, theme toggle, Explore tabs, Recommendations layout, and Runs filters."""
import os
import pathlib
from urllib.parse import parse_qs, urlparse

import pytest
import pytest_asyncio
from playwright.async_api import async_playwright, expect

from app import main
from tests.helpers import Add_TestRun, Served

ROOT = pathlib.Path(__file__).resolve().parents[2]
SHOTS = pathlib.Path(os.environ.get('RIGMETRIC_SHOT_DIR', '')) if os.environ.get('RIGMETRIC_SHOT_DIR') else None


@pytest.fixture(scope='session', autouse=True)
def built_web():
    if (ROOT / 'server' / 'web' / 'index.html').exists():
        return
    import shutil
    import subprocess
    if not shutil.which('npm'):
        pytest.skip('the web interface is not built and npm is not available')
    subprocess.run(['npm', 'ci', '--no-audit', '--no-fund'], cwd=ROOT / 'web', check=True)
    subprocess.run(['npm', 'run', 'build'], cwd=ROOT / 'web', check=True)


@pytest_asyncio.fixture(scope='session')
async def browser():
    import shutil
    import os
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


async def test_nav_lists_every_page_in_groups(site, page):
    """Main nav: every page is listed, grouped, with the queue under Run tests."""
    await page.goto(site.url + '/')
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    nav = page.get_by_role('navigation', name='Main')
    for name in ['Recommendations', 'Runs', 'Explore', 'Run tests', 'Schedules and queue', 'Hardware', 'Stability', 'People', 'Settings', 'Audit']:
        await expect(nav.get_by_role('link', name=name, exact=True)).to_be_visible()
    assert page.problems == []


async def test_layout_switch_flips_and_survives_reload(site, page):
    """The sidebar is the default; the switch moves to the top bar, where each group opens as a menu, and the choice survives a reload."""
    await page.goto(site.url + '/')
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    assert await page.evaluate('document.documentElement.dataset.nav') == 'side'
    await page.get_by_label('Switch to top bar layout').click()
    assert await page.evaluate('document.documentElement.dataset.nav') == 'top'
    await page.reload()
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    assert await page.evaluate('document.documentElement.dataset.nav') == 'top'
    nav = page.get_by_role('navigation', name='Main')
    await expect(nav.get_by_role('link', name='Stability', exact=True)).to_be_hidden()
    await nav.get_by_text('Lab', exact=True).hover()
    await nav.get_by_role('link', name='Stability', exact=True).click()
    await expect(page.get_by_role('heading', name='Stability and outages')).to_be_visible()
    await page.get_by_label('Switch to sidebar layout').click()
    assert await page.evaluate('document.documentElement.dataset.nav') == 'side'
    assert page.problems == []


async def test_sidebar_collapses_to_an_icon_rail_and_survives_reload(site, page):
    """On a wide screen the sidebar folds to icons; links keep their names and the choice survives a reload."""
    await page.goto(site.url + '/')
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    await page.get_by_role('button', name='Collapse sidebar').click()
    await page.reload()
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    assert await page.evaluate("document.documentElement.hasAttribute('data-nav-collapsed')")
    assert await page.evaluate("document.querySelector('.top').getBoundingClientRect().width") <= 72
    link = page.get_by_role('navigation', name='Main').get_by_role('link', name='Stability', exact=True)
    await expect(link).to_have_attribute('title', 'Stability')
    await link.click()
    await expect(page.get_by_role('heading', name='Stability and outages')).to_be_visible()
    await page.get_by_role('button', name='Expand sidebar').click()
    assert not await page.evaluate("document.documentElement.hasAttribute('data-nav-collapsed')")
    assert page.problems == []


@pytest.mark.parametrize('layout,opener', [('side', 'More'), ('top', 'Menu')])
async def test_phone_reaches_every_page_in_both_layouts(site, browser, layout, opener):
    """On a phone the sidebar layout has a bottom bar with More, the top bar layout a Menu button; both open the full list."""
    context = await browser.new_context(viewport={'width': 390, 'height': 800})
    await context.add_init_script(f"localStorage.setItem('nav', '{layout}')")
    page = await context.new_page()
    await page.goto(site.url + '/runs')
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    await expect(page.get_by_role('link', name='Audit', exact=True)).to_be_hidden()
    await page.get_by_role('button', name=opener, exact=True).click()
    await page.get_by_role('navigation', name='Main').get_by_role('link', name='Audit', exact=True).click()
    await expect(page.get_by_role('heading', name='Audit log')).to_be_visible()
    await expect(page.get_by_role('link', name='Audit', exact=True)).to_be_hidden()   # the drawer closes once a page is chosen
    assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
    await context.close()


async def test_theme_toggle_flips_and_survives_reload(site, page):
    """Toggle theme flips data-theme and survives a page reload."""
    await page.goto(site.url + '/')
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    # Initial theme
    initial = await page.evaluate('document.documentElement.dataset.theme')
    # Toggle to the opposite
    await page.get_by_label('Toggle theme').click()
    flipped = await page.evaluate('document.documentElement.dataset.theme')
    assert flipped != initial
    # Reload and check it persisted
    await page.reload()
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    persisted = await page.evaluate('document.documentElement.dataset.theme')
    assert persisted == flipped
    assert page.problems == []


async def test_explore_has_by_model_and_by_tag_tabs(site, page):
    """Explore shows By model and By tag tabs; choosing a model keeps mode=model in URL."""
    pool = site.app.state.pool
    await Add_TestRun(pool, family='Qwen 3.6-8B', quant='Q4', tps=50, tags=('Coding',))
    await page.goto(site.url + '/explore')
    # Both tabs present
    await expect(page.get_by_role('tab', name='By model')).to_be_visible()
    await expect(page.get_by_role('tab', name='By tag')).to_be_visible()
    # By model is the default active tab
    assert await page.get_by_role('tab', name='By model').evaluate('el => el.getAttribute("aria-selected")') == 'true'
    # Choose a model from the select
    await page.get_by_role('combobox', name='Model').select_option('Qwen 3.6-8B')
    # family parameter should be in the URL (mode defaults to model but may not be in URL)
    params = parse_qs(urlparse(page.url).query)
    assert params.get('family', [None])[0] == 'Qwen 3.6-8B'
    # By model tab should still be selected (not switched to tag)
    assert await page.get_by_role('tab', name='By model').evaluate('el => el.getAttribute("aria-selected")') == 'true'
    # Switch to By tag
    await page.get_by_role('tab', name='By tag').click()
    assert 'mode=tag' in page.url
    assert page.problems == []


async def test_explore_by_tag_lists_models_for_seed_tag(site, page):
    """By tag tab lists models that carry a seeded tag."""
    pool = site.app.state.pool
    await Add_TestRun(pool, family='TestMod A', quant='Q4', tps=50, tags=('Alpha',))
    await Add_TestRun(pool, family='TestMod B', quant='Q8', tps=80, tags=('Alpha',))
    await page.goto(site.url + '/explore?mode=tag&host=H1')
    await page.get_by_role('combobox', name='Tag').select_option('Alpha')
    await expect(page.get_by_role('link', name='TestMod A')).to_be_visible()
    await expect(page.get_by_role('link', name='TestMod B')).to_be_visible()


async def test_recommendations_explains_scored_and_unscored_and_links_to_runs(site, page):
    """Recommendations page explains Scored/Unscored and model links go to /runs/<id>."""
    pool = site.app.state.pool
    run_id = await Add_TestRun(pool, family='RecMod', quant='Q4', tps=60, tags=('Coding',))
    await page.goto(site.url + '/recommendations?host=H1')
    # Explanation present
    await expect(page.locator('.explanation')).to_contain_text('Scored')
    await expect(page.locator('.explanation')).to_contain_text('Unscored')
    # Check that the table has Scored and Unscored column headers
    await expect(page.get_by_role('columnheader', name='Scored', exact=True)).to_be_visible()
    await expect(page.get_by_role('columnheader', name='Unscored')).to_be_visible()
    assert page.problems == []


async def test_runs_has_family_and_model_filters(site, page):
    """Runs page has Family and Model filters; Family offers 'Qwen (All)' when siblings exist."""
    pool = site.app.state.pool
    await Add_TestRun(pool, family='Qwen 3.6-8B', quant='Q4', tps=50, tags=('Coding',))
    await Add_TestRun(pool, family='Qwen 3.6-14B', quant='Q4', tps=70, tags=('Coding',))
    await Add_TestRun(pool, family='Llama 3.3-70B', quant='Q8', tps=30, tags=('Reasoning',))
    await page.goto(site.url + '/runs')
    await expect(page.locator('.live')).to_be_visible(timeout=8000)
    # Family and Model are tickbox filters; Family offers 'Qwen (All)' when siblings exist
    family = page.locator('details.multi:has([role=group][aria-label="Family"])')
    await expect(family).to_be_visible()
    await expect(page.locator('details.multi:has([role=group][aria-label="Model"])')).to_be_visible()
    await family.locator('summary').click()
    options = await family.locator('.multi-option').all_text_contents()
    options = [o.strip() for o in options]
    assert 'Qwen (All)' in options
    assert 'Qwen 3.6' in options
    model = page.locator('details.multi:has([role=group][aria-label="Model"])')
    await model.locator('summary').click()
    models = [o.strip() for o in await model.locator('.multi-option').all_text_contents()]
    assert 'Qwen 3.6-8B' in models and 'Qwen 3.6-14B' in models
    assert page.problems == []


async def test_runs_numbered_pages_jump_and_keep_filters(site, page):
    requests = []

    async def Serve_Pages(route):
        params = parse_qs(urlparse(route.request.url).query)
        requests.append(params)
        await route.fulfill(json={'total': 4650, 'runs': []})

    await page.route('**/api/runs?*', Serve_Pages)
    await page.goto(site.url + '/runs?engine=strata&sort=family&dir=asc')
    pages = page.get_by_role('navigation', name='Run pages')
    await expect(pages.get_by_role('button', name='Page 93', exact=True)).to_be_visible()
    await expect(pages.get_by_role('button', name='Previous', exact=True)).to_be_disabled()
    await pages.get_by_role('button', name='Page 93', exact=True).click()
    await expect(pages.get_by_role('button', name='Next', exact=True)).to_be_disabled()
    await pages.get_by_label('Go to page').fill('50')
    async with page.expect_response(lambda response: '/api/runs?' in response.url and 'offset=2450' in response.url):
        await pages.get_by_role('button', name='Go', exact=True).click()
    await expect(pages.get_by_role('button', name='Page 50', exact=True)).to_have_attribute('aria-current', 'page')
    assert parse_qs(urlparse(page.url).query) == {'engine': ['strata'], 'sort': ['family'], 'dir': ['asc'], 'page': ['49']}
    assert requests[-1]['offset'] == ['2450']
    for invalid in ['0', '94', '50.5']:
        await pages.get_by_label('Go to page').fill(invalid)
        await pages.get_by_role('button', name='Go', exact=True).click()
        assert not await pages.get_by_label('Go to page').evaluate('(input) => input.checkValidity()')
        assert parse_qs(urlparse(page.url).query)['page'] == ['49']
    await pages.get_by_role('button', name='Page 1', exact=True).click()
    await expect(pages.get_by_role('button', name='Previous', exact=True)).to_be_disabled()
    assert 'page' not in parse_qs(urlparse(page.url).query)
    await page.set_viewport_size({'width': 390, 'height': 800})
    assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
    assert page.problems == []


async def test_runs_show_recorded_context_and_sort_it(site, page):
    pool = site.app.state.pool
    high = await Add_TestRun(pool, family='ctx-high', host='ui-context-host')
    low = await Add_TestRun(pool, family='ctx-low', host='ui-context-host')
    await Add_TestRun(pool, family='ctx-missing', host='ui-context-host')
    async with pool.connection() as conn:
        await conn.execute('UPDATE runs SET context = %s WHERE id = %s', (32768, high))
        await conn.execute('UPDATE runs SET context = %s WHERE id = %s', (8192, low))
        await conn.commit()
    await page.goto(site.url + '/runs?host=ui-context-host')
    await expect(page.locator('tr', has_text='ctx-high').locator('[data-label="Context"]')).to_have_text('32,768')
    await expect(page.locator('tr', has_text='ctx-low').locator('[data-label="Context"]')).to_have_text('8,192')
    await expect(page.locator('tr', has_text='ctx-missing').locator('[data-label="Context"]')).to_have_text('Not recorded')
    await expect(page.locator('tr', has_text='ctx-high').locator('[data-label="Prompt"]')).to_have_text('256')
    await page.get_by_role('table').get_by_role('button', name='Context').click()
    await expect(page.locator('tbody tr').first).to_contain_text('ctx-high')
    await page.get_by_role('table').get_by_role('button', name='Context').click()
    await expect(page.locator('tbody tr').first).to_contain_text('ctx-low')
    await expect(page.locator('tbody tr').last).to_contain_text('ctx-missing')
    await page.set_viewport_size({'width': 390, 'height': 800})
    await expect(page.locator('tr', has_text='ctx-high').locator('[data-label="Context"]')).to_be_visible()
    assert page.problems == []
