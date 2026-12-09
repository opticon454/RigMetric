import hashlib
import httpx
import pytest_asyncio

from app import main
from tests.helpers import Run_App


@pytest_asyncio.fixture
async def client(database_url, monkeypatch, tmp_path):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')

    dl_dir = tmp_path / 'downloads'
    dl_dir.mkdir()

    bin_a = b'fake binary alpha 00001111'
    bin_b = b'fake binary beta aabbccdd'
    (dl_dir / 'alpha.bin').write_bytes(bin_a)
    (dl_dir / 'beta.bin').write_bytes(bin_b)

    sha_a = hashlib.sha256(bin_a).hexdigest()
    sha_b = hashlib.sha256(bin_b).hexdigest()
    (dl_dir / 'SHA256SUMS').write_text(f'{sha_a}  alpha.bin\n{sha_b}  beta.bin\n')

    monkeypatch.setenv('RIGMETRIC_DOWNLOADS_DIR', str(dl_dir))

    app = main.Create_App()
    async with Run_App(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as c:
            c.app = app
            yield c


async def test_list_downloads(client):
    r = (await client.get('/api/downloads')).json()
    names = {e['file'] for e in r}
    assert names == {'alpha.bin', 'beta.bin'}
    for e in r:
        assert 'size_bytes' in e
        assert 'sha256' in e
        assert e['os'] == ''
        assert e['arch'] == ''
    alpha = [e for e in r if e['file'] == 'alpha.bin'][0]
    assert alpha['size_bytes'] == len(b'fake binary alpha 00001111')
    assert alpha['sha256'] == hashlib.sha256(b'fake binary alpha 00001111').hexdigest()


async def test_download_file(client):
    r = await client.get('/downloads/alpha.bin')
    assert r.status_code == 200
    assert r.content == b'fake binary alpha 00001111'
    assert 'attachment' in r.headers['content-disposition']


async def test_download_404_path_traversal(client):
    r = await client.get('/downloads/..%2Fx')
    # Path traversal must be rejected; secure implementations may return 400, 403, or 404
    assert r.status_code in {400, 403, 404}


async def test_download_404_unknown(client):
    r = await client.get('/downloads/doesnotexist.bin')
    assert r.status_code == 404
