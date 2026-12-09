"""The Hosts page: request an agent update, see it pending, then see how it ended."""
import hashlib

from playwright.async_api import expect

from tests.test_browser_hardware import Add_Host, FakeAgent, browser, built_web, page, site  # noqa: F401  (fixtures)

BUILD = b'a new agent build'


async def test_an_admin_can_request_an_update_and_sees_it_pending_then_failed(site, page, tmp_path, monkeypatch):
    (tmp_path / 'rigmetric-agent-linux-amd64').write_bytes(BUILD)
    (tmp_path / 'SHA256SUMS').write_text(f'{hashlib.sha256(BUILD).hexdigest()}  rigmetric-agent-linux-amd64\n')
    monkeypatch.setenv('RIGMETRIC_DOWNLOADS_DIR', str(tmp_path))
    host = await Add_Host(site, 'update-ui-host')
    agent = FakeAgent(site.url, host['token'])
    await agent.Connect()
    await page.goto(site.url + '/hosts')
    card = page.locator('article.host', has_text='update-ui-host')
    await card.get_by_role('button', name='Update agent when idle').click()
    await expect(card.get_by_role('status').filter(has_text='Update pending')).to_be_visible()
    await expect(card.get_by_role('button', name='Cancel agent update')).to_be_visible()
    request = await agent.Recv()   # the host is idle, so the server asks the agent at once
    assert request['type'] == 'agent.update' and request['path'] == '/downloads/rigmetric-agent-linux-amd64'
    await agent.Send(type='agent.update.result', ok=False, file=request['file'], error='the download failed')
    await expect(card.get_by_text('Last agent update failed: the download failed')).to_be_visible()
    await expect(card.get_by_role('button', name='Update agent when idle')).to_be_visible()
    await agent.Close()
    assert not page.problems, page.problems
