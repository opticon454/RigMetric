"""API keys for the engines on a machine: set under Hardware, kept in a protected file, never returned, and sent to the agent."""
import asyncio
import json
import os
import stat

import httpx
import pytest_asyncio
from websockets.asyncio.client import connect

from app import main
from tests.helpers import Served

SECRET = 'sk-engine-secret-0123456789'


@pytest_asyncio.fixture
async def site(database_url, monkeypatch, tmp_path):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_MANAGED_SECRETS_DIR', str(tmp_path / 'secrets'))
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '600')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '600')
    served = Served(main.Create_App())
    await served.Start()
    served.secrets = tmp_path / 'secrets'
    yield served
    await served.Stop()


async def Connect_Agent(site, token, engines):
    ws = await connect(site.url.replace('http', 'ws') + '/ws/agent', additional_headers={'Authorization': f'Bearer {token}'})
    await ws.send(json.dumps({'type': 'hello', 'os': 'linux', 'arch': 'amd64', 'agent_version': 't', 'capabilities': ['endpoint', 'speed'], 'hardware': {}, 'engines': engines}))
    assert json.loads(await ws.recv())['type'] == 'welcome'
    return ws


async def Next(ws):
    while True:
        message = json.loads(await asyncio.wait_for(ws.recv(), 10))
        if message['type'] != 'discovery.settings':   # sent after every welcome and not what these tests are about
            return message


async def test_a_key_is_stored_in_a_protected_file_never_returned_and_sent_to_the_agent(site):
    async with httpx.AsyncClient(base_url=site.url) as http:
        host = (await http.post('/api/hosts', json={'name': 'key-host'})).json()
        engines = [{'name': 'strata', 'engine': 'strata', 'base_url': 'http://192.0.2.9:8080'}, {'name': 'llama-swap', 'engine': 'llama-swap', 'base_url': 'http://192.0.2.9:9292'}]
        agent = await Connect_Agent(site, host['token'], engines)
        listed = (await http.get(f"/api/hosts/{host['id']}/engine-keys")).json()['engines']
        assert [(e['name'], e['has_key']) for e in listed] == [('strata', False), ('llama-swap', False)]
        assert (await http.put(f"/api/hosts/{host['id']}/engine-keys/strata", json={'key': ''})).status_code == 422
        saved = await http.put(f"/api/hosts/{host['id']}/engine-keys/strata", json={'key': SECRET})
        assert saved.status_code == 200 and SECRET not in saved.text
        assert await Next(agent) == {'type': 'engine.keys', 'keys': {'strata': SECRET}}   # delivered to the connected agent
        listed = (await http.get(f"/api/hosts/{host['id']}/engine-keys")).json()
        assert SECRET not in json.dumps(listed) and [(e['name'], e['has_key']) for e in listed['engines']] == [('strata', True), ('llama-swap', False)]
        files = [p for p in (site.secrets / 'engine-keys' / host['id']).iterdir()]
        assert len(files) == 1 and stat.S_IMODE(files[0].stat().st_mode) == 0o600 and files[0].read_text() == SECRET
        async with http.stream('GET', '/api/hosts') as response:
            assert SECRET not in (await response.aread()).decode()   # not in any host data
        audit = (await http.get('/api/audit?limit=100')).json()
        assert any(a['action'] == 'engine_key.set' and a['target'] == 'key-host/strata' for a in audit) and SECRET not in json.dumps(audit)
        await agent.close()
        again = await Connect_Agent(site, host['token'], engines)   # a reconnecting agent is given its keys straight after the welcome
        assert await Next(again) == {'type': 'engine.keys', 'keys': {'strata': SECRET}}
        assert (await http.delete(f"/api/hosts/{host['id']}/engine-keys/strata")).status_code == 204
        assert await Next(again) == {'type': 'engine.keys', 'keys': {}}   # the full set, so a removed key is forgotten
        assert not (site.secrets / 'engine-keys' / host['id']).exists() or not list((site.secrets / 'engine-keys' / host['id']).iterdir())
        await again.close()


async def test_the_agent_can_report_its_engines_again_and_removing_a_host_removes_its_keys(site):
    async with httpx.AsyncClient(base_url=site.url) as http:
        host = (await http.post('/api/hosts', json={'name': 'inv-host'})).json()
        agent = await Connect_Agent(site, host['token'], [{'name': 'strata', 'engine': 'strata', 'base_url': 'http://x', 'models': []}])
        await http.put(f"/api/hosts/{host['id']}/engine-keys/strata", json={'key': SECRET})
        await Next(agent)
        await agent.send(json.dumps({'type': 'inventory', 'os': 'linux', 'arch': 'amd64', 'agent_version': 't', 'hardware': {},
                                     'engines': [{'name': 'strata', 'engine': 'strata', 'base_url': 'http://x', 'models': ['qwen-big']}]}))
        for _ in range(50):
            mine = [h for h in (await http.get('/api/hosts')).json() if h['id'] == host['id']][0]   # the database is shared by the whole run
            engines = (mine['hardware'].get('agent') or {}).get('engines') or []
            if engines and engines[0].get('models') == ['qwen-big']:
                break
            await asyncio.sleep(0.1)
        assert engines[0]['models'] == ['qwen-big']   # the models it could list once it had the key
        folder = site.secrets / 'engine-keys' / host['id']
        assert folder.is_dir()
        await agent.close()
        assert (await http.delete(f"/api/hosts/{host['id']}")).status_code == 204
        assert not folder.exists()
        assert (await http.put(f"/api/hosts/{host['id']}/engine-keys/strata", json={'key': SECRET})).status_code == 404


async def test_model_profiles_share_one_key_and_existing_agents_receive_every_alias(site):
    from app.engine_keys import Save_Key

    async with httpx.AsyncClient(base_url=site.url) as http:
        host = (await http.post('/api/hosts', json={'name': 'profile-key-host'})).json()
        base = f"/api/hosts/{host['id']}/engine-keys"
        engines = [{'name': f'llama.cpp--{model}', 'engine': 'llama.cpp', 'base_url': 'http://example.test:8080'} for model in ('model-a', 'model-b')]
        engines += [{'name': 'other', 'engine': 'llama.cpp', 'base_url': 'http://example.test:8081'}]
        agent = await Connect_Agent(site, host['token'], engines)
        Save_Key(host['id'], 'llama.cpp--model-a', SECRET)
        rows = (await http.get(base)).json()['engines']
        assert [(r['name'], r['has_key']) for r in rows] == [('llama.cpp', True), ('other', False)]
        await agent.close()
        agent = await Connect_Agent(site, host['token'], engines)
        assert (await Next(agent))['keys'] == {'llama.cpp': SECRET, 'llama.cpp--model-a': SECRET, 'llama.cpp--model-b': SECRET}
        assert (await http.put(base + '/llama.cpp--model-b', json={'key': 'replacement-example-key'})).status_code == 200
        assert set((await Next(agent))['keys'].values()) == {'replacement-example-key'}
        assert len(list((site.secrets / 'engine-keys' / host['id']).iterdir())) == 1
        engines.append({'name': 'llama.cpp--model-c', 'engine': 'llama.cpp', 'base_url': 'http://example.test:8080'})
        await agent.send(json.dumps({'type': 'inventory', 'os': 'linux', 'arch': 'amd64', 'hardware': {}, 'engines': engines}))
        assert (await Next(agent))['keys']['llama.cpp--model-c'] == 'replacement-example-key'
        assert (await http.delete(base + '/llama.cpp')).status_code == 204
        assert (await Next(agent))['keys'] == {}
        await agent.close()


async def test_conflicting_legacy_profile_keys_are_preserved_until_explicitly_replaced(site):
    from app.engine_keys import Save_Key, Get_Keys

    async with httpx.AsyncClient(base_url=site.url) as http:
        host = (await http.post('/api/hosts', json={'name': 'legacy-profile-keys'})).json()
        engines = [{'name': f'engine--{m}', 'engine': 'example', 'base_url': 'http://example.test:8080'} for m in ('a', 'b')]
        Save_Key(host['id'], 'engine--a', 'example-key-a')
        Save_Key(host['id'], 'engine--b', 'example-key-b')
        agent = await Connect_Agent(site, host['token'], engines)
        assert (await Next(agent))['keys'] == {'engine--a': 'example-key-a', 'engine--b': 'example-key-b'}
        base = f"/api/hosts/{host['id']}/engine-keys"
        rows = (await http.get(base)).json()['engines']
        assert len(rows) == 1 and rows[0]['key_conflict']
        assert 'example-key' not in json.dumps(rows)
        await http.put(base + '/engine', json={'key': SECRET})
        assert Get_Keys(host['id']) == {'engine': SECRET}
        assert set((await Next(agent))['keys'].values()) == {SECRET}
        await agent.close()


def test_engine_key_groups_keep_separate_endpoints_and_engine_types_isolated():
    from app.engine_keys import Group_Engines

    engines = [{'name': 'engine--a', 'engine': 'example', 'base_url': 'http://example.test:8080'},
               {'name': 'engine--b', 'engine': 'example', 'base_url': 'http://example.test:8081'},
               {'name': 'other--a', 'engine': 'another', 'base_url': 'http://example.test:8080'},
               {'name': 'unknown-a'}, {'name': 'unknown-b'}, {'name': 'cloud-example', 'cloud': True}]
    groups = Group_Engines({'agent': {'engines': engines}})
    assert len(groups) == 5 and len({g['name'] for g in groups}) == 5
    assert all(len(g['profiles']) == 1 for g in groups)
