"""Runs page: select all and delete."""
import asyncio

import pytest
from playwright.async_api import expect

from tests.helpers import Add_TestRun
from tests.test_browser_runtests import site, page, browser, built_web  # noqa: F401  (the shared fixtures)


async def test_select_all_then_delete_removes_the_runs(site, page):
    for i in range(3):
        await Add_TestRun(site.app.state.pool, family=f'bulk-del-{i}', host='bulk-del-host')
    await page.goto(site.url + '/runs?q=bulk-del')
    await expect(page.locator('tbody tr', has_text='bulk-del-host')).to_have_count(3)
    await page.get_by_label('Select all runs on this page').check()
    await expect(page.get_by_role('button', name='Delete 3')).to_be_visible()
    page.once('dialog', lambda d: asyncio.ensure_future(d.accept()))
    await page.get_by_role('button', name='Delete 3').click()
    await expect(page.get_by_text('3 runs deleted')).to_be_visible()
    await expect(page.locator('tbody tr', has_text='bulk-del-host')).to_have_count(0)
