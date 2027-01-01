import json
import re
from uuid import uuid4

import pytest_asyncio
from mcp import Client
from playwright.async_api import expect
from psycopg.types.json import Jsonb

from tests.conftest import New_TestDatabase
from tests.helpers import Add_TestRun
from tests.test_api import client
from tests.test_browser import Tick, browser, built_web, page, site
from tests.test_compare import Add_Answers
from tests.test_mcp import server


@pytest_asyncio.fixture
async def database_url():
    async with New_TestDatabase() as url:
        yield url


async def Seed_HostQuality(pool):
    hosts = {}
    for machine, score, tps in [('test-machine-a', 90, 42), ('test-machine-b', 40, 123)]:
        speed = await Add_TestRun(pool, host=machine, family='same-model', tps=tps, gpu_mode='test-gpu')
        async with pool.connection() as conn:
            row = await (await conn.execute('SELECT host_id FROM runs WHERE id = %s', (speed,))).fetchone()
        host_id = row['host_id']
        quality, other = [
            await Add_TestRun(pool, kind='quality', host=machine, host_id=host_id, family=family, gpu_mode='test-gpu',
                              scores={'reasoning': q, 'tools': q}, summary={'method_id': 'shared-method'})
            for family, q in [('same-model', score), ('other-model', 65)]
        ]
        await Add_TestRun(pool, host=machine, family='other-model', tps=tps, gpu_mode='test-gpu')
        await Add_Answers(pool, quality, score)
        await Add_Answers(pool, other, 65)
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE quality_scores SET extra = %s WHERE run_id = ANY(%s) AND set_name = 'reasoning'",
                (Jsonb({'suite': 'local_bench', 'task_id': 'reasoning-apples', 'comparison_key': 'same-config'}), [quality, other]))
        hosts[machine] = {'id': str(host_id), 'quality': str(quality), 'other': str(other), 'score': score, 'tps': tps}

    # Smoke results cannot pick a method or affect the default host.
    for _ in range(3):
        await Add_TestRun(pool, kind='quality', host='test-machine-a', family='method-check',
                          scores={'reasoning': 55}, summary={'method_id': 'retired-method'},
                          settings={'smoke': True})
    # Count a result under the registered ID even if the historical name differs.
    a_id = hosts['test-machine-a']['id']
    await Add_TestRun(pool, kind='quality', host='old-machine-name', host_id=a_id, family='method-check',
                      scores={'coding': 45})
    # A matching name without a registered ID is not evidence of machine identity.
    orphan = await Add_TestRun(pool, kind='quality', host='test-machine-a', family='same-model', identify=False,
                               scores={'reasoning': 100, 'tools': 100}, summary={'method_id': 'shared-method'})
    await Add_TestRun(pool, host='test-machine-c', family='same-model', tps=250)
    return hosts, str(orphan)


async def test_quality_api_groups_by_machine_and_resolves_id_or_name(client):
    hosts, orphan = await Seed_HostQuality(client.app.state.pool)
    inventory = (await client.get('/api/quality-hosts')).json()
    assert [(h['name'], h['quality_results']) for h in inventory] == [
        ('test-machine-a', 3), ('test-machine-b', 2), ('test-machine-c', 0),
    ]
    for path, params, key in (
        ('/api/standings', {'set': 'reasoning'}, 'rows'),
        ('/api/dashboards/tradeoff', {}, 'points'),
        ('/api/dashboards/recommendations', {}, 'results'),
    ):
        grouped = (await client.get(path, params=params)).json()
        assert set(grouped) == {'hosts'}
        assert [g['host'] for g in grouped['hosts']] == [{k: h[k] for k in ('id', 'name')} for h in inventory]
        assert (await client.get(path, params={**params, 'host': str(uuid4())})).status_code == 404
        for data in grouped['hosts'][:2]:
            machine = data['host']['name']
            expected = hosts[machine]
            wanted = 'same-model' if machine == 'test-machine-a' else 'other-model'
            assert data[key]
            for selector in (machine, expected['id']):
                assert (await client.get(path, params={**params, 'host': selector})).json() == data
            if key == 'rows':
                assert data['rows'][0]['family'] == wanted
                assert data['method_id'] == 'shared-method'
                assert {r['id'] for r in data['rows']} == {expected['quality'], expected['other']}
            if key == 'points':
                point = next(p for p in data['points'] if p['family'] == 'same-model')
                assert (point['quality'], point['tps']) == (expected['score'], expected['tps'])
                assert point['setups'] == [{'host': machine, 'gpus': 'test-gpu'}]
                assert all(p['setups'][0]['host'] == machine for p in data['frontier'])
                assert all(c['point']['setups'][0]['host'] == machine for c in data['cards'])
            if key == 'results':
                assert data['leaders']['quality']['family'] == wanted
                assert data['overall']['leaders'][0]['family'] == wanted
                assert data['gpu_leaders'][0]['leader']['family'] == wanted
                assert data['results'][0]['best_quality']['family'] == wanted
                assert data['results'][0]['recommended']['family'] == wanted
                apples = next(task for task in data['reference_tasks'] if task['task_id'] == 'reasoning-apples')
                assert [p['run_id'] for p in apples['profiles'] if p['is_best']] == [
                    expected['quality'] if wanted == 'same-model' else expected['other']]
        last = grouped['hosts'][-1]
        if key == 'points':
            assert last['points'] == [] and last['unscored'][0]['tps'] == 250
        if key == 'results':
            assert last['leaders'] == {'quality': None, 'speed': None}
            assert last['results'][0]['best_quality'] is None

    a, b = hosts['test-machine-a'], hosts['test-machine-b']
    ids = [a['quality'], b['quality'], b['other'], orphan, a['other']]
    response = (await client.get('/api/compare', params={'ids': ','.join(ids)})).json()
    assert [r['run']['id'] for r in response['runs']] == ids
    assert all('versus_first' not in run for run in response['runs'])
    groups = {g['host']['id']: g['comparisons'] for g in response['hosts']}
    assert set(groups) == {a['id'], b['id']}
    assert [(v['against'], v['run_id'], v['verdict']) for v in groups[a['id']]] == [(a['quality'], a['other'], 'a better')]
    assert [(v['against'], v['run_id'], v['verdict']) for v in groups[b['id']]] == [(b['quality'], b['other'], 'b better')]
    scoped = (await client.get('/api/compare', params={'ids': ','.join(ids), 'host': b['id']})).json()
    assert scoped == {'runs': response['runs'], 'host': {'id': b['id'], 'name': 'test-machine-b'}, 'comparisons': groups[b['id']]}


async def test_quality_mcp_tools_use_the_same_machine_shapes(server):
    app, base = server
    hosts, _ = await Seed_HostQuality(app.state.pool)
    a, b = hosts['test-machine-a'], hosts['test-machine-b']
    async with Client(base + '/mcp/') as mcp:
        for tool, params, field in [
            ('get_standings', {'set_name': 'reasoning'}, 'rows'),
            ('get_tradeoff', {}, 'points'),
            ('get_recommendations', {}, 'leaders'),
            ('compare_runs', {'run_ids': [a['quality'], b['quality'], b['other']]}, 'comparisons'),
        ]:
            grouped = json.loads((await mcp.call_tool(tool, params)).content[0].text)
            group = next(g for g in grouped['hosts'] if g['host']['id'] == b['id'])
            assert group[field]
            scoped = json.loads((await mcp.call_tool(tool, {**params, 'host': 'test-machine-b'})).content[0].text)
            assert scoped[field] == group[field]
            if tool == 'compare_runs':
                assert [v['against'] for v in scoped[field]] == [b['quality']]
            if tool == 'get_recommendations':
                assert scoped['leaders']['quality']['family'] == 'other-model'


async def test_quality_pages_use_one_machine_and_compare_only_within_it(site, page):
    hosts, _ = await Seed_HostQuality(site.app.state.pool)
    a, b = hosts['test-machine-a'], hosts['test-machine-b']
    await page.goto(site.url + '/standings')
    reasoning = page.get_by_role('region', name='Reasoning', exact=True)
    await expect(reasoning.get_by_role('link', name='same-model Q4')).to_have_count(2)   # all machines
    await Tick(page, 'Machine', 'test-machine-b')
    await expect(reasoning.get_by_role('link', name='same-model Q4')).to_have_attribute('href', '/runs/' + b['quality'])
    await Tick(page, 'Quality set', 'Tool calling')
    await expect(reasoning).to_have_count(0)

    await page.goto(site.url + '/recommendations?host=test-machine-a')
    dot = page.locator('svg.chart g.dot').and_(page.get_by_label('same-model Q4 on', exact=False))
    await expect(dot).to_have_count(1)
    await page.get_by_role('combobox', name='Machine', exact=True).select_option(b['id'])
    await expect(dot).to_have_attribute('aria-label', re.compile(r'123.*40'))
    await expect(page.locator('svg.chart g.dot')).to_have_count(2)
    await expect(page.locator('.hero-name')).to_contain_text('other-model')

    await page.goto(f"{site.url}/compare?ids={a['quality']},{b['quality']}")
    await expect(page.get_by_text('Quality runs from different machines', exact=False)).to_be_visible()
    await expect(page.get_by_role('rowheader', name=re.compile('^Verdict against'))).to_have_count(0)
    scores = page.get_by_role('row').filter(has_text='Quality: reasoning')
    await expect(scores).to_contain_text('90')
    await expect(scores).to_contain_text('40')
    assert page.problems == []


async def test_recommendations_pool_machines_without_averaging_them(client):
    hosts, _ = await Seed_HostQuality(client.app.state.pool)
    for path in ('/api/dashboards/tradeoff', '/api/dashboards/recommendations'):
        for choice in ('all', 'test-machine-a,test-machine-b'):
            data = (await client.get(path, params={'hosts': choice})).json()
            names = {m['name'] for m in data['machines']}
            assert {'test-machine-a', 'test-machine-b'} <= names
            assert ('test-machine-c' in names) == (choice == 'all')
    data = (await client.get('/api/dashboards/tradeoff', params={'hosts': 'all'})).json()
    same = {p['host']: p['quality'] for p in data['points'] if p['family'] == 'same-model'}
    assert same == {name: h['score'] for name, h in hosts.items()}
    recs = (await client.get('/api/dashboards/recommendations', params={'hosts': 'all'})).json()
    assert {part['host']['name'] for part in recs['hosts']} == {*hosts, 'test-machine-c'}
    assert {part['host']['name']: part['leaders']['quality']['family'] for part in recs['hosts'] if part['leaders']['quality']} == {
        'test-machine-a': 'same-model', 'test-machine-b': 'other-model',
    }
    one = (await client.get('/api/dashboards/tradeoff', params={'hosts': 'test-machine-b'})).json()
    assert {p['host'] for p in one['points']} == {'test-machine-b'}


async def test_recommendations_family_filter_and_speed_only_models(client):
    pool = client.app.state.pool
    await Add_TestRun(pool, host='family-host', family='Qwen9-8B', tps=9)
    await Add_TestRun(pool, host='family-host', family='Gemma-9-12B', tps=30)
    for path, key in (('/api/dashboards/tradeoff', 'unscored'), ('/api/dashboards/recommendations', 'results')):
        data = (await client.get(path, params={'hosts': 'family-host', 'model_family': 'Qwen'})).json()
        assert data[key]
        assert 'Gemma' not in str(data[key])
