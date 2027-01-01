from datetime import datetime, timedelta, timezone

import httpx
from psycopg.types.json import Jsonb
import pytest_asyncio

from app import main
from tests.helpers import Add_TestRun, Run_App


@pytest_asyncio.fixture
async def client(database_url, monkeypatch):
    monkeypatch.setenv('RIGMETRIC_DATABASE_URL', database_url)
    monkeypatch.setenv('RIGMETRIC_AUTH', 'off')
    monkeypatch.setenv('RIGMETRIC_SCHEDULER_INTERVAL', '60')
    monkeypatch.setenv('RIGMETRIC_WATCHDOG_INTERVAL', '60')
    app = main.Create_App()
    async with Run_App(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://t') as c:
            c.app = app
            yield c


async def test_health_is_open(client):
    assert (await client.get('/api/health')).json() == {'status': 'ok'}
    assert (await client.get('/api/auth/status')).json()['auth'] == 'off'


async def test_run_filters_sort_and_exports(client):
    a = await Add_TestRun(client.app.state.pool, family='filt-a', quant='Q4', tps=50, tags=('Coding',), host='HX')
    await Add_TestRun(client.app.state.pool, family='filt-b', quant='Q8', tps=80, tags=('Reasoning',), host='HY', gpu_mode='both')
    r = (await client.get('/api/runs?family=filt-a,filt-b&sort=family&dir=asc')).json()
    assert [x['family'] for x in r['runs']] == ['filt-a', 'filt-b'] and r['total'] == 2
    assert (await client.get('/api/runs?family=filt-a,filt-b&tag=Reasoning')).json()['total'] == 1
    assert (await client.get('/api/runs?family=filt-a&host=HY')).json()['total'] == 0
    assert (await client.get("/api/runs?q=FILT-b")).json()['total'] == 1
    assert (await client.get('/api/runs?family=x%27%3B+DROP+TABLE+runs%3B--')).json()['total'] == 0   # bound parameter, not interpolated
    csv = (await client.get('/api/export/runs.csv?family=filt-a,filt-b')).text.splitlines()
    assert csv[0].startswith('id,kind,status') and len(csv) == 3
    js = (await client.get('/api/export/runs.json?family=filt-a')).json()
    assert js[0]['decode_tokens_per_second'] == 50
    assert (await client.get('/api/export/runs.xml')).status_code == 404
    assert (await client.get(f'/api/runs/{a}')).json()['run']['family'] == 'filt-a'
    assert (await client.get('/api/runs/00000000-0000-0000-0000-000000000000')).status_code == 404
    opts = (await client.get('/api/filters')).json()
    assert 'filt-a' in opts['family'] and 'Coding' in opts['tag']


async def test_recommendations_name_the_model_that_wins_the_most_contests(client):
    pool = client.app.state.pool
    for fam, tps, q in [('ow-fast', 300, 60), ('ow-good', 100, 90), ('ow-alone', 50, 99)]:
        tags = ('ow-solo',) if fam == 'ow-alone' else ('ow-a', 'ow-b')
        await Add_TestRun(pool, family=fam, quant='Q', tps=tps, tags=tags)
        await Add_TestRun(pool, kind='quality', family=fam, quant='Q', tps=None, prompt_tokens=None, scores={'reasoning': q, 'tools': q}, tags=tags)
    d = (await client.get('/api/dashboards/recommendations?host=H1')).json()
    by = {w['family']: w for w in d['overall']['leaders']}
    assert by['ow-good']['quality_wins'] == 2 and by['ow-fast']['speed_wins'] == 2   # a win in each of the two tags
    assert 'ow-alone' not in by   # a tag with one model holds no contest
    assert d['overall']['contests'] >= 4 and all(w['wins'] == w['quality_wins'] + w['speed_wins'] for w in d['overall']['leaders'])
    scores = [w['score'] for w in d['overall']['leaders']]
    assert scores == sorted(scores, reverse=True)   # ranked by the balanced score
    assert by['ow-fast']['score'] > by['ow-good']['score']
    assert d['overall']['tags'] >= 2 and by['ow-fast']['suits_all'] and by['ow-fast']['tags_scored'] == 2   # scored in both of its tags
    rec = {r['tag']: r['recommended'] for r in d['results']}
    assert rec['ow-a']['family'] == 'ow-fast' and 0 < rec['ow-a']['balanced'] <= 1   # each task tag names its own best all-rounder   # second best at quality and best at speed beats best at quality and a third as fast
    assert {g['gpu_mode'] for g in d['gpu_leaders']} >= {'a5000'}   # the default test GPU setup has its own leader
    one = (await client.get('/api/dashboards/recommendations?gpu_mode=A5000&host=H1')).json()   # case does not matter
    assert one['gpu'] == 'A5000' and one['results']
    assert (await client.get('/api/dashboards/recommendations?gpu_mode=nope')).status_code == 404
    async with pool.connection() as conn:   # leave the shared test database as it was for the tests that rank every model
        await conn.execute("DELETE FROM runs WHERE family LIKE 'ow-%%'")
        await conn.commit()


async def test_filter_lists_follow_the_chosen_model_and_the_data(client):
    pool = client.app.state.pool
    await Add_TestRun(pool, family='cas-one', quant='QA')
    await Add_TestRun(pool, family='cas-one', quant='QB')
    two = await Add_TestRun(pool, family='cas-two', quant='QC')
    opts = (await client.get('/api/filters?family=cas-one')).json()
    assert {'QA', 'QB'} <= set(opts['quantisation']) and 'QC' not in opts['quantisation']   # only that model's quantisations
    assert 'cas-two' in opts['family']   # the model list ignores its own choice
    assert (await client.get('/api/filters?family=cas-two&quantisation=QC')).json()['quantisation'] == ['QC']
    assert 'QC' in (await client.get('/api/filters')).json()['quantisation']   # no choice: everything, as before
    assert (await client.delete(f'/api/runs/{two}')).status_code == 200
    assert 'cas-two' not in (await client.get('/api/filters')).json()['family']   # removed models drop out


async def test_ram_filter_lists_what_was_tested_and_narrows_the_results(client):
    pool = client.app.state.pool
    a = await Add_TestRun(pool, family='ram-fam', quant='Q1', tps=40)
    b = await Add_TestRun(pool, family='ram-fam', quant='Q1', tps=80)
    c = await Add_TestRun(pool, family='ram-fam', quant='Q1', tps=90)
    async with pool.connection() as conn:
        for run, hw in ((a, {'memory_total_kib': 131353364, 'configured_memory_speeds': ['3600 MT/s']}),   # imported record
                        (b, {'memory_total_kib': 131353220, 'dimms': [{'configured_speed': '5600 MT/s'}]}),   # live agent record
                        (c, {'memory_total_kib': 32752804})):   # size only
            await conn.execute('UPDATE runs SET hardware = %s WHERE id = %s', (Jsonb(hw), run))
        await conn.commit()
    opts = (await client.get('/api/filters?family=ram-fam')).json()['ram']
    assert opts == ['128 GB @ 3600 MT/s', '128 GB @ 5600 MT/s', '32 GB']
    assert (await client.get('/api/runs?family=ram-fam&ram=128 GB @ 5600 MT/s')).json()['total'] == 1
    assert (await client.get('/api/runs?family=ram-fam&ram=32 GB')).json()['total'] == 1
    assert (await client.get('/api/filters?family=ram-fam&ram=32 GB')).json()['quantisation'] == ['Q1']
    rec = (await client.get('/api/dashboards/recommendations?ram=128 GB @ 5600 MT/s&host=H1')).json()
    assert rec['ram'] == '128 GB @ 5600 MT/s' and '32 GB' in rec['ram_options']
    fast = [r for r in rec['results'] if r['fastest'] and r['fastest']['family'] == 'ram-fam']
    assert fast and fast[0]['fastest']['tps'] == 80   # only the 5600 run counts
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM runs WHERE family = 'ram-fam'")
        await conn.commit()


async def test_tradeoff_frontier_cards_and_unscored(client):
    pool, fam = client.app.state.pool, 'tr'
    for quant, tps, quality, vram in [('A', 200, 60, 10000), ('B', 120, 85, 12000), ('C', 100, 70, 12000), ('D', 40, 90, 40000), ('E', 150, None, 8000)]:
        await Add_TestRun(pool, family=fam, quant=quant, tps=tps, vram_mib=vram, tags=('TradeTag',))
        if quality is not None:
            await Add_TestRun(pool, kind='quality', family=fam, quant=quant, tps=None, prompt_tokens=None, scores={'reasoning': quality, 'tools': quality})
    # a quality run with only one set is below min_sets and must not score the model
    await Add_TestRun(pool, family=fam, quant='F', tps=300, tags=('TradeTag',))
    await Add_TestRun(pool, kind='quality', family=fam, quant='F', tps=None, prompt_tokens=None, scores={'reasoning': 99})
    data = (await client.get('/api/dashboards/tradeoff?host=H1')).json()
    mine = {p['quantisation']: p for p in data['points'] if p['family'] == fam}
    assert set(mine) == {'A', 'B', 'C', 'D'}
    assert {p['quantisation']: p['related_quality']['reason'] for p in data['unscored'] if p['family'] == fam} == {
        'E': 'other_quantisation', 'F': 'insufficient_sets',
    }
    ranks = {p['quantisation']: p['frontier_rank'] for p in data['frontier'] if p['family'] == fam}
    assert 'C' not in ranks and set(ranks) >= {'A', 'B', 'D'}   # C is slower and worse than B
    assert mine['B']['bucket'] == '9-16 GB' and mine['D']['bucket'] == '33-64 GB'
    assert any('Fastest with quality 80' in c['title'] for c in data['cards'])
    only = (await client.get('/api/dashboards/tradeoff?bucket=33-64 GB&host=H1')).json()
    assert all(p['bucket'] == '33-64 GB' for p in only['points'])
    rec = {r['tag']: r for r in (await client.get('/api/dashboards/recommendations?host=H1')).json()['results']}
    assert rec['TradeTag']['best_quality']['quantisation'] == 'D' and rec['TradeTag']['fastest']['quantisation'] == 'F'


async def test_tradeoff_leaves_out_quality_runs_that_did_not_work(client):
    pool, fam = client.app.state.pool, 'valid-check'
    for quant, tps in (('A', 100), ('B', 120)):
        await Add_TestRun(pool, family=fam, quant=quant, tps=tps)
    await Add_TestRun(pool, kind='quality', family=fam, quant='A', tps=None, prompt_tokens=None, scores={'reasoning': 80, 'tools': 80},
                      summary={'total': 200, 'truncated': 4, 'errors': 1})   # within the limits: counts
    # every reply cut off (a stored run from before agents sent verdicts), and a run a newer agent marked invalid: neither may score B
    await Add_TestRun(pool, kind='quality', family=fam, quant='B', tps=None, prompt_tokens=None, scores={'reasoning': 0, 'tools': 0},
                      summary={'total': 200, 'truncated': 200, 'errors': 0})
    await Add_TestRun(pool, kind='quality', family=fam, quant='B', tps=None, prompt_tokens=None, scores={'reasoning': 95, 'tools': 95}, status='invalid',
                      summary={'validity': {'status': 'invalid', 'reasons': ['3 of 100 requests failed']}})
    data = (await client.get('/api/dashboards/tradeoff?host=H1')).json()
    scored = {p['quantisation']: p['quality'] for p in data['points'] if p['family'] == fam}
    assert scored == {'A': 80}
    assert 'B' in {p['quantisation'] for p in data['unscored'] if p['family'] == fam}


async def test_plans_validate_and_catalogue(client):
    tests = (await client.get('/api/tests')).json()
    ids = {t['id'] for t in tests}
    assert {'speed.short', 'quality.tools', 'quality.instructions', 'quality.coding', 'quality.reasoning',
            'quality.longcontext', 'quality.needle', 'load.coldstart'} <= ids
    needle = next(t for t in tests if t['id'] == 'quality.needle')
    assert needle['params'] == {'size': 100, 'thinking': 'off'}
    public = [t for t in tests if t['group'] == 'Public benchmarks']
    assert {t['id'] for t in public} == {
        'quality.mmlupro', 'quality.gpqa', 'quality.ifeval', 'quality.humanevalplus', 'quality.mbppplus', 'quality.bfcl',
    }
    mmlu = next(t for t in public if t['id'] == 'quality.mmlupro')
    assert mmlu['params'] == {'thinking': 'off', 'sample': '10%'}
    assert mmlu['title'] == 'MMLU-Pro (10% sample, 1,203 of 12,032 questions; scores within about 3 points of the full set)'
    assert all(t['params'] == {'thinking': 'off'} for t in public if t is not mmlu)
    for params, status in [
        ({'size': 1203}, 201), ({'size': 1204}, 422), ({'sample': 'full', 'size': 12032}, 201),
        ({'sample': 'full', 'size': 12033}, 422), ({'sample': 'other'}, 422),
    ]:
        response = await client.post('/api/plans', json={
            'name': f'MMLU {params}', 'steps': [{'test': 'quality.mmlupro', 'params': params}],
        })
        assert response.status_code == status, response.text
    assert {t['id'] for t in public if 'docker' in t['needs']} == {
        'quality.ifeval', 'quality.humanevalplus', 'quality.mbppplus', 'quality.bfcl',
    }
    assert not ids & {'quality.gsm8k', 'quality.mmlu', 'quality.lmeval', 'quality.inspect', 'agent.cli', 'agent.terminalbench', 'load.rate'}
    assert (await client.post('/api/plans', json={'name': 'p', 'steps': [{'test': 'nope'}]})).status_code == 422
    assert (await client.post('/api/plans', json={'name': '', 'steps': [{'test': 'speed.short'}]})).status_code == 422
    ok = await client.post('/api/plans', json={'name': 'order', 'steps': [{'test': 'quality.reasoning'}, {'test': 'speed.short', 'params': {'runs': 2}}]})
    assert ok.status_code == 201
    got = [p for p in (await client.get('/api/plans')).json() if p['name'] == 'order'][0]
    assert [s['test'] for s in got['steps']] == ['quality.reasoning', 'speed.short']   # order is preserved
    swapped = await client.put(f"/api/plans/{got['id']}", json={'steps': list(reversed(got['steps']))})
    assert [s['test'] for s in swapped.json()['steps']] == ['speed.short', 'quality.reasoning']


async def test_hosts_tokens_and_profile_secrets(client):
    r = await client.post('/api/hosts', json={'name': 'api-host'})
    assert r.status_code == 201 and r.json()['token'].startswith('rml_')
    assert (await client.post('/api/hosts', json={'name': 'api-host'})).status_code == 409
    hid = r.json()['id']
    assert (await client.patch(f'/api/hosts/{hid}/profile', json={'maintenance': True})).json()['maintenance'] is True
    assert (await client.patch(f'/api/hosts/{hid}/profile', json={'power': {'ha_token': 'x'}, 'ha_token': 'x'})).status_code == 422
    listed = [h for h in (await client.get('/api/hosts')).json() if h['name'] == 'api-host'][0]
    assert 'token_hash' not in listed and listed['online'] is False


async def test_schedules_validate_and_compute_next_run(client):
    pool = client.app.state.pool
    host = (await client.post('/api/hosts', json={'name': 'sched-host'})).json()
    plan = (await client.post('/api/plans', json={'name': 'sp', 'steps': [{'test': 'speed.short'}]})).json()
    base = {'plan_id': plan['id'], 'host_id': host['id']}
    assert (await client.post('/api/schedules', json={**base, 'kind': 'cron', 'cron': 'not a cron'})).status_code == 422
    assert (await client.post('/api/schedules', json={**base, 'kind': 'once', 'run_at': '2030-01-01T10:00:00'})).status_code == 422   # no zone
    ok = await client.post('/api/schedules', json={**base, 'kind': 'cron', 'cron': '0 2 * * *', 'tz': 'Australia/Perth'})
    assert ok.status_code == 201
    nxt = ok.json()['next_run_at']
    assert nxt[11:16] == '18:00'   # 02:00 in Perth (UTC+8) is 18:00 UTC the day before
    assert (await client.post('/api/schedules', json={**base, 'kind': 'cron', 'cron': '0 2 * * *', 'tz': 'Mars/Base'})).status_code == 422

    # DELETE host without delete_results: runs stay
    host_r = await client.post('/api/hosts', json={'name': 'del-test-host'})
    hid_r = host_r.json()['id']
    await Add_TestRun(client.app.state.pool, family='dr-fam', host='del-test-host')
    runs_before = (await client.get('/api/runs?host=del-test-host')).json()['total']
    assert runs_before >= 1
    assert (await client.delete(f'/api/hosts/{hid_r}')).status_code == 204
    async with client.app.state.pool.connection() as conn:
        still_exists = await (await conn.execute("SELECT count(*) AS n FROM runs WHERE host_name = 'del-test-host'")).fetchone()
    assert still_exists['n'] >= 1

    # DELETE host with delete_results=true: runs removed, count returned
    host2 = await client.post('/api/hosts', json={'name': 'del-results-host'})
    hid2 = host2.json()['id']
    await Add_TestRun(client.app.state.pool, family='dr2-fam', host='del-results-host', host_id=hid2)
    await Add_TestRun(client.app.state.pool, family='dr2-fam2', host='del-results-host', host_id=hid2)
    count_before = (await client.get(f'/api/hosts/{hid2}/results-count')).json()['count']
    assert count_before >= 2
    resp = (await client.delete(f'/api/hosts/{hid2}?delete_results=true')).json()
    assert resp == {'removed': True, 'runs_deleted': count_before}
    async with client.app.state.pool.connection() as conn:
        remaining = await (await conn.execute("SELECT count(*) AS n FROM runs WHERE host_name = 'del-results-host'")).fetchone()
    assert remaining['n'] == 0

    # GET results-count returns run count
    host3 = await client.post('/api/hosts', json={'name': 'count-host'})
    hid3 = host3.json()['id']
    await Add_TestRun(client.app.state.pool, family='cnt-fam', host='count-host', identify=False)
    r = (await client.get(f'/api/hosts/{hid3}/results-count')).json()
    assert 'count' in r and isinstance(r['count'], int)


async def test_concurrency_shared_filter_and_tradeoff_exclusion(client):
    pool = client.app.state.pool
    fam = 'conc-fam'
    solo_id = await Add_TestRun(pool, family=fam, quant='Q1', tps=100.0, host='H1')
    await Add_TestRun(pool, kind='quality', family=fam, quant='Q1', host='H1', scores={'reasoning': 90, 'tools': 85})
    shared_settings = {'concurrency': {'group_id': 'g1', 'models': 2, 'peers': [{'engine': 'x', 'model': 'y'}]}}
    shared_id = await Add_TestRun(pool, family=fam, quant='Q2', tps=80.0, host='H1', settings=shared_settings)
    await Add_TestRun(pool, kind='quality', family=fam, quant='Q2', host='H1', settings=shared_settings, scores={'reasoning': 80, 'tools': 75})
    runs = (await client.get('/api/runs')).json()['runs']
    solo_run = next(r for r in runs if r['id'] == str(solo_id))
    shared_run = next(r for r in runs if r['id'] == str(shared_id))
    assert solo_run['concurrent_models'] == 1 and solo_run['concurrent_group'] is None
    assert shared_run['concurrent_models'] == 2 and shared_run['concurrent_group'] == 'g1'
    tradeoff_all = (await client.get('/api/dashboards/tradeoff?host=H1')).json()
    tradeoff_solo = (await client.get('/api/dashboards/tradeoff?host=H1&shared_excluded=1')).json()
    tradeoff_shared = (await client.get('/api/dashboards/tradeoff?host=H1&include_shared=true')).json()
    assert tradeoff_all['shared_excluded'] == 2
    assert tradeoff_solo['points'] == tradeoff_all['points']
    assert len(tradeoff_shared['points']) > len(tradeoff_solo['points'])
    assert tradeoff_shared['shared_excluded'] == 0
    q1_solo = next((p for p in tradeoff_solo['points'] if p['family'] == fam and p['quantisation'] == 'Q1'), None)
    q2_solo = next((p for p in tradeoff_solo['points'] if p['family'] == fam and p['quantisation'] == 'Q2'), None)
    q1_shared = next((p for p in tradeoff_shared['points'] if p['family'] == fam and p['quantisation'] == 'Q1'), None)
    q2_shared = next((p for p in tradeoff_shared['points'] if p['family'] == fam and p['quantisation'] == 'Q2'), None)
    assert q1_solo is not None and q2_solo is None
    assert q1_shared is not None and q2_shared is not None


async def test_tradeoff_quality_and_run_link_follow_the_selected_speed_filters(client):
    pool = client.app.state.pool
    selected = dict(family='chart-filter', quant='Q4', host='ChartHost', engine='ChosenEngine', gpu_mode='chosen-gpu')
    speed = await Add_TestRun(pool, **selected, tps=123)
    await Add_TestRun(pool, **selected, kind='quality', scores={'reasoning': 90, 'tools': 90})
    for overrides in [dict(host='OtherHost'), dict(engine='OtherEngine'), dict(gpu_mode='other-gpu'),
                      dict(finished=datetime.now(timezone.utc) - timedelta(days=10))]:
        await Add_TestRun(pool, **(selected | overrides), kind='quality', scores={'reasoning': 10, 'tools': 10})
    await Add_TestRun(pool, **selected, prompt_tokens=32000, tps=999)
    await Add_TestRun(pool, **(selected | {'host': 'OtherHost'}), tps=999)
    data = (await client.get('/api/dashboards/tradeoff?host=ChartHost&engine=ChosenEngine&gpu_mode=chosen-gpu&since_days=1')).json()
    assert len(data['points']) == 1
    point = data['points'][0]
    assert point['quality'] == 90 and point['tps'] == 123 and point['run_id'] == str(speed)
    assert point['setups'] == [{'host': 'ChartHost', 'gpus': 'chosen-gpu'}]


async def test_tradeoff_groups_only_runs_within_five_percent_on_both_axes(client):
    pool = client.app.state.pool
    model = dict(family='tradeoff-grouping', host='tradeoff-machine', tags=('grouping',))
    by_gpu = {}
    for gpu, speeds, quality in [('GPU A', [103, 105, 70], 84), ('GPU B', [100], 80),
                                 ('GPU C', [96], 81), ('GPU D', [102], 93), ('GPU E', [102, 101], None)]:
        by_gpu[gpu] = [str(await Add_TestRun(pool, **model, gpu_mode=gpu, tps=tps)) for tps in speeds]
        if quality is not None:
            await Add_TestRun(pool, **model, kind='quality', gpu_mode=gpu, scores={'reasoning': quality, 'tools': quality})

    for selection in ({'host': model['host']}, {'hosts': model['host']}):
        data = (await client.get('/api/dashboards/tradeoff', params=selection)).json()
        merged, quality_split, speed_split, same_gpu_split = data['points']
        assert (merged['tps'], merged['quality'], merged['runs']) == (103, 82, 3)
        assert [(m['gpus'], m['tps'], m['quality'], m['runs']) for m in merged['members']] == [
            ('GPU A', 104, 84, 2), ('GPU B', 100, 80, 1),
        ]
        assert [{r['id'] for r in m['speed_runs']} for m in merged['members']] == [set(by_gpu['GPU A'][:2]), set(by_gpu['GPU B'])]
        assert (quality_split['run_id'], quality_split['quality']) == (by_gpu['GPU D'][0], 93)
        assert (speed_split['run_id'], speed_split['tps']) == (by_gpu['GPU C'][0], 96)
        assert same_gpu_split['run_id'] == by_gpu['GPU A'][2]
        assert len({p['point_id'] for p in data['points']}) == 4
        assert [p['point_id'] for p in data['frontier']] == [merged['point_id'], quality_split['point_id']]
        linked, = data['unscored']
        assert (linked['run_id'], linked['point_id'], linked['tps'], linked['runs']) == (by_gpu['GPU E'][1], by_gpu['GPU E'][0], 101.5, 2)
        assert [r['id'] for r in linked['members'][0]['speed_runs']] == by_gpu['GPU E'][::-1]
        assert linked['related_quality']['reason'] == 'other_gpu' and 'quality' not in linked

    recs = (await client.get('/api/dashboards/recommendations', params={'host': model['host']})).json()
    assert (recs['results'][0]['scored'], recs['results'][0]['unscored'], recs['overall']['contests']) == (1, 0, 0)


async def test_tradeoff_links_only_the_best_eligible_quality_on_the_same_machine(client):
    pool = client.app.state.pool
    host, remote = 'related-test-machine', 'related-test-remote'
    now = datetime.now(timezone.utc)
    scores = {'reasoning': 84, 'tools': 84, 'coding': 84}

    async def Add_Quality(family, gpu='GPU A', method='current', thinking='off', quant='Q4', values=None, **extra):
        return str(await Add_TestRun(pool, kind='quality', family=family, quant=quant, gpu_mode=gpu,
                                    scores=values or scores, summary={'method_id': method, 'thinking': thinking},
                                    **({'host': host, 'engine': 'Quality engine'} | extra)))

    for i in range(5):
        await Add_Quality('reference', finished=now - timedelta(days=i))

    families = ('direct', 'gpu', 'version', 'thinking', 'quant', 'missing', 'partial', 'split')
    speeds = {family: str(await Add_TestRun(pool, host=host, family=family, gpu_mode='GPU A', tps=50 + i * 20, tags=('related-test',)))
              for i, family in enumerate(families)}
    await Add_Quality('direct')
    await Add_Quality('gpu', gpu='GPU B', finished=now, values={'reasoning': 80, 'tools': 80})
    await Add_Quality('gpu', gpu='GPU C', finished=now - timedelta(days=3))
    chosen = await Add_Quality('GPU', gpu='GPU D', quant='q4', finished=now - timedelta(days=1),
                               values={'reasoning': 80, 'tools': 98, 'coding': 98})
    repeat = await Add_Quality('gpu', gpu='GPU D', finished=now - timedelta(days=2), values={'reasoning': 98})
    prior = await Add_Quality('gpu', method='earlier')
    await Add_Quality('gpu', thinking='on')
    version = await Add_Quality('version', method='earlier')
    await Add_Quality('version', thinking='on')
    await Add_Quality('version', gpu='GPU B', values={'reasoning': 99})
    thinking = await Add_Quality('thinking', method='thinking-method', thinking='on')
    await Add_Quality('thinking', quant='Q8')
    quants = [await Add_Quality('quant', quant=q) for q in ('Q6', 'Q8')]
    await Add_Quality('missing', gpu='GPU D', host=remote)
    await Add_TestRun(pool, host=remote, family='missing', gpu_mode='GPU D', tps=40)
    await Add_Quality('missing', settings={'smoke': True})
    await Add_Quality('missing', status='invalid')
    partial = await Add_Quality('partial', values={'tools': 100})
    await Add_Quality('split', gpu='GPU B', values={'tools': 100})
    await Add_Quality('split', gpu='GPU C', values={'reasoning': 100})
    await Add_TestRun(pool, host=host, family='partial', engine='Second engine', gpu_mode='GPU A', tps=75)

    for params in ({'host': host}, {'hosts': f'{host},{remote}'}):
        data = (await client.get('/api/dashboards/tradeoff', params=params)).json()
        points = {p['family']: p for p in data['points']}
        lower = {p['family']: p['related_quality'] for p in data['unscored']}
        assert {name: result['reason'] for name, result in lower.items()} == {
            'gpu': 'other_gpu', 'version': 'other_version', 'thinking': 'other_thinking', 'quant': 'other_quantisation',
            'missing': 'not_tested', 'partial': 'insufficient_sets', 'split': 'insufficient_sets',
        }
        if 'hosts' in params:
            assert points['missing']['host'] == remote
        assert [p['runs'] for p in data['unscored'] if p['family'] == 'partial'] == [1, 1]
        assert points['direct']['members'][0]['quality_engines'] == ['Quality engine']
        assert {p['family'] for p in data['frontier']} == {'direct'}
        assert all(c['point']['run_id'] != speeds['gpu'] for c in data['cards'])
        assert all('quality' not in p and 'frontier_rank' not in p for p in data['unscored'])
        linked = lower['gpu']
        assert (linked['score'], linked['sets'], linked['runs']) == (95, 3, 2)
        assert {s['run_id'] for s in linked['sources']} == {chosen, repeat}
        assert {s['gpu_mode'] for s in linked['sources']} == {'GPU D'}
        assert {s['method_id'] for s in linked['sources']} == {'current'}
        assert {s['thinking'] for s in linked['sources']} == {'off'}
        assert {s['run_id'] for s in lower['version']['sources']} == {version}
        assert {s['run_id'] for s in lower['thinking']['sources']} == {thinking}
        assert {s['run_id'] for s in lower['quant']['sources']} == set(quants)
        assert {s['quantisation'] for s in lower['quant']['sources']} == {'Q6', 'Q8'}
        assert {s['run_id'] for s in lower['partial']['sources']} == {partial}
        assert not lower['missing']['sources']

    selected = (await client.get('/api/dashboards/tradeoff', params={'host': host, 'family': 'gpu', 'gpu_mode': 'GPU A',
                                                                     'engine': 'Momoe', 'min_sets': 4})).json()['unscored'][0]['related_quality']
    assert selected['reason'] == 'other_version' and 'score' not in selected
    assert {s['run_id'] for s in selected['sources']} == {prior}
    filtered = (await client.get('/api/dashboards/tradeoff', params={'host': host, 'family': 'gpu', 'gpu_mode': 'GPU A',
                                                                     'engine': 'Momoe'})).json()['unscored'][0]['related_quality']
    assert filtered['score'] == 95

    recs = (await client.get('/api/dashboards/recommendations', params={'host': host})).json()
    assert recs['leaders']['quality']['point']['run_id'] == speeds['direct']
    task = next(r for r in recs['results'] if r['tag'] == 'related-test')
    assert task['best_quality']['run_id'] == speeds['direct']
    assert task['recommended']['run_id'] == speeds['direct']

    response = await client.get(f"/api/runs/{speeds['gpu']}")
    assert response.status_code == 200
    related = response.json()['related_quality']
    assert related[0] == {
        'run_id': chosen, 'set_name': 'coding', 'engine': 'Quality engine', 'gpu_mode': 'GPU D',
        'quantisation': 'q4', 'thinking': 'off', 'method_id': 'current', 'question_count': 100,
        'percent': 98, 'finished_at': (now - timedelta(days=1)).isoformat(), 'differences': ['engine', 'GPU setup'],
    }
    assert next(s for s in related if s['run_id'] == prior)['differences'] == ['engine', 'test version']
    assert {s['gpu_mode'] for s in related} == {'GPU A', 'GPU B', 'GPU C', 'GPU D'}
    for family in ('missing', 'quant'):
        assert (await client.get(f'/api/runs/{speeds[family]}')).json()['related_quality'] == []
    assert 'related_quality' not in (await client.get(f'/api/runs/{chosen}')).json()


async def test_recommendations_show_quality_led_and_speed_led_leaders_that_follow_their_rules(client):
    pool = client.app.state.pool
    for family, tps, quality in [('lean-fast', 100, 96), ('lean-good', 80, 100), ('lean-slow', 10, 100)]:
        await Add_TestRun(pool, family=family, quant='LEAN-Q4', tps=tps)
        await Add_TestRun(pool, family=family, quant='LEAN-Q4', kind='quality', scores={'reasoning': quality, 'tools': quality})
    data = (await client.get('/api/dashboards/recommendations?quantisation=LEAN-Q4&host=H1')).json()
    assert data['leaders']['quality']['family'] == 'lean-good'   # lean-slow ties on quality but is below the readable speed
    assert data['leaders']['speed']['family'] == 'lean-fast'     # fastest of those within 5 points of the best
    assert data['leader_rules'] == {'readable_tps': 20, 'quality_margin': 5}
    point = data['leaders']['quality']['point']
    assert (point['runs'], point['machines'], point['quality_sets'], data['sets_total']) == (1, 1, 2, 6)
    assert point['setups'] == [{'host': 'H1', 'gpus': 'a5000'}]


async def test_model_series_works_with_the_empty_search_path_pg_restore_uses(client):
    """A restore creates generated columns with search_path empty; a function that finds its helper through the path then fails (issue 137)."""
    async with client.app.state.pool.connection() as conn:
        normal = (await (await conn.execute("SELECT public.model_series_of('Qwen3.6-35B-A3B') AS v")).fetchone())['v']
        async with conn.transaction():
            await conn.execute("SET LOCAL search_path = ''")
            assert (await (await conn.execute("SELECT public.model_series_of('Qwen3.6-35B-A3B') AS v")).fetchone())['v'] == normal == 'Qwen 3.6'


async def test_multi_target_plans_reject_incomplete_targets(client):
    catalog = (await client.get('/api/tests')).json()
    assert next(t for t in catalog if t['id'] == 'speed.multi')['params']['targets'] == []
    for targets in [None, [], [{'engine': 'first'}], [None, {'engine': 'second'}], [{'engine': ''}, {'engine': 'second'}]]:
        result = await client.post('/api/plans', json={'name': 'multi validation', 'steps': [{'test': 'speed.multi', 'params': {'targets': targets}}]})
        assert result.status_code == 422
    result = await client.post('/api/plans', json={'name': 'multi valid', 'steps': [{'test': 'speed.multi', 'params': {'targets': [{'engine': 'first'}, {'engine': 'second'}]}}]})
    assert result.status_code == 201


async def test_a_finished_run_can_be_deleted_with_its_scores_but_not_a_running_one(client):
    pool = client.app.state.pool
    done = await Add_TestRun(pool, kind='quality', family='del-me', scores={'reasoning': 80})
    going = await Add_TestRun(pool, family='del-running', status='running')
    assert (await client.delete(f'/api/runs/{going}')).status_code == 409
    assert (await client.delete(f'/api/runs/{done}')).status_code == 200
    assert (await client.delete(f'/api/runs/{done}')).status_code == 404
    async with pool.connection() as conn:
        left = await (await conn.execute('SELECT count(*) AS n FROM quality_scores WHERE run_id = %s', (done,))).fetchone()
    assert left['n'] == 0
    assert (await client.get(f'/api/runs/{going}')).status_code == 200


async def test_tradeoff_can_be_narrowed_to_a_model_and_quantisation(client):
    pool = client.app.state.pool
    for fam, quant in [('nr-a', 'Q4'), ('nr-a', 'Q8'), ('nr-b', 'Q4')]:
        await Add_TestRun(pool, family=fam, quant=quant, tps=100, host='nr-host')
        await Add_TestRun(pool, kind='quality', family=fam, quant=quant, tps=None, prompt_tokens=None, scores={'reasoning': 80, 'tools': 80}, host='nr-host')
    def keys(d):
        return {(p['family'], p['quantisation']) for p in d['points']}
    assert keys((await client.get('/api/dashboards/tradeoff?host=nr-host&family=nr-a')).json()) == {('nr-a', 'Q4'), ('nr-a', 'Q8')}
    assert keys((await client.get('/api/dashboards/tradeoff?host=nr-host&family=nr-a&quantisation=Q8')).json()) == {('nr-a', 'Q8')}


async def test_quantisation_filters_runs_exports_and_all_recommendation_results(client):
    pool = client.app.state.pool
    for quant, speed in [('FILTER-Q4', 40), ('FILTER-Q8', 80)]:
        await Add_TestRun(pool, family='quant-filter', quant=quant, tps=speed, tags=('Quant filter',))
        run = await Add_TestRun(pool, kind='quality', family='quant-filter', quant=quant, tps=None,
                                scores={'reasoning': speed, 'tools': speed}, tags=('Quant filter',))
        async with pool.connection() as conn:
            await conn.execute("UPDATE quality_scores SET extra = %s WHERE run_id = %s",
                               (Jsonb({'suite': 'local_bench', 'task_id': 'coding-bug'}), run))
            await conn.commit()
    for selected, expected in [('FILTER-Q4', {'FILTER-Q4'}), ('FILTER-Q4,FILTER-Q8', {'FILTER-Q4', 'FILTER-Q8'}), ('missing-quant', set())]:
        params = {'quantisation': selected}
        runs = (await client.get('/api/runs', params=params)).json()['runs']
        assert {r['quantisation'] for r in runs} == expected
        exported = (await client.get('/api/export/runs.json', params=params)).json()
        assert {r['quantisation'] for r in exported} == expected
        data = (await client.get('/api/dashboards/recommendations', params={**params, 'host': 'H1'})).json()
        points = [p for row in data['results'] for p in (row['best_quality'], row['fastest']) if p]
        assert {p['quantisation'] for p in points} <= expected
        assert {w['quantisation'] for w in data['overall']['leaders']} <= expected
        assert {g['leader']['quantisation'] for g in data['gpu_leaders'] if g['leader']} <= expected
        profiles = [p for task in data['reference_tasks'] for p in task['profiles']]
        assert {p['run_id'] for p in profiles} == {r['id'] for r in runs if r['kind'] == 'quality'}
        if expected:
            assert points and profiles
        else:
            assert data['results'] == []
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM runs WHERE family = 'quant-filter'")
        await conn.commit()


async def test_job_pages_cover_the_whole_queue_and_filter_before_paging(client):
    import json

    host = (await client.post('/api/hosts', json={'name': 'job-page-host'})).json()['id']
    steps = [{'test': 'speed.short', 'params': {'engine': 'main', 'model': 'batch', 'gpus': ['gpu-page']}}]
    async with client.app.state.pool.connection() as conn:
        await conn.execute('UPDATE hosts SET hardware = %s WHERE id = %s', (Jsonb({
            'gpus': [{'uuid': 'gpu-page', 'name': 'Page GPU'}],
            'catalog': {'engines': [{'name': 'main', 'context': 32768, 'configured': True}]},
        }), host))
        await conn.execute("""INSERT INTO jobs (host_id, trigger, steps, queued_at)
            SELECT %s, 'manual', %s, now() - make_interval(secs => i) FROM generate_series(1, 355) i""", (host, Jsonb(steps)))
        last = await (await conn.execute('SELECT id FROM jobs WHERE host_id = %s ORDER BY queued_at LIMIT 1', (host,))).fetchone()
        mixed = steps + [{'test': 'quality.reasoning', 'params': {'engine': 'main', 'context': 8192}}]
        await conn.execute('UPDATE jobs SET steps = %s WHERE id = %s', (Jsonb(mixed), last['id']))
        await conn.commit()
    params = {'paged': 'true', 'host_id': host, 'limit': 50}
    try:
        seen = []
        for offset in range(0, 450, 50):
            d = (await client.get('/api/jobs', params={**params, 'offset': offset})).json()
            assert d['total'] == 355
            assert len(d['jobs']) == min(50, max(0, 355 - offset))
            seen.extend(j['id'] for j in d['jobs'])
        assert len(seen) == len(set(seen)) == 355
        assert 'job-page-host' in d['options']['host']
        assert d['jobs'] == []
        filtered = (await client.get('/api/jobs', params={**params, 'filters': json.dumps({'context': '8,192', 'gpus': 'page gpu'}), 'sort': 'context', 'dir': 'asc'})).json()
        assert filtered['total'] == 1 and filtered['jobs'][0]['id'] == str(last['id'])
        assert filtered['jobs'][0]['contexts'] == [8192, 32768]
        assert filtered['jobs'][0]['engines'] == 'main' and filtered['jobs'][0]['models'] == 'batch'
        legacy = (await client.get('/api/jobs', params={'host_id': host, 'limit': 50, 'offset': 350})).json()
        assert isinstance(legacy, list) and len(legacy) == 5
        for invalid in ({'filters': '[]'}, {'filters': '{'}, {'filters': '{"status": "queued"}'}, {'filters': '{"host": [3]}'}, {'filters': '{"x": "a"}'}, {'sort': 'id; DELETE FROM jobs'}, {'dir': 'oops'}, {'tz': '../UTC'}):
            assert (await client.get('/api/jobs', params={**params, **invalid})).status_code == 400
        for invalid in ({'offset': -1}, {'limit': 0}):
            assert (await client.get('/api/jobs', params={**params, **invalid})).status_code == 422
        async with client.app.state.pool.connection() as conn:
            await conn.execute("UPDATE jobs SET status = 'done' WHERE id = %s", (last['id'],))
            await conn.commit()
        unrecorded = (await client.get('/api/jobs', params={**params, 'status': 'done'})).json()
        assert unrecorded['jobs'][0]['contexts'] == []   # current profiles cannot establish an old job's actual limit
        async with client.app.state.pool.connection() as conn:
            await conn.execute('INSERT INTO runs (job_id, kind, source, context) VALUES (%s, %s, %s, %s)', (last['id'], 'speed', 'live', 4096))
            await conn.commit()
        actual = (await client.get('/api/jobs', params={**params, 'sort': 'context', 'dir': 'asc', 'limit': 1})).json()
        assert actual['jobs'][0]['contexts'] == [4096]   # recorded limits survive later engine profile changes
    finally:
        async with client.app.state.pool.connection() as conn:
            await conn.execute('DELETE FROM runs WHERE job_id IN (SELECT id FROM jobs WHERE host_id = %s)', (host,))
            await conn.execute('DELETE FROM jobs WHERE host_id = %s', (host,))
            await conn.execute('DELETE FROM hosts WHERE id = %s', (host,))
            await conn.commit()


async def test_removing_a_scheduled_template_keeps_its_schedule(client):
    steps = [{'test': 'speed.short'}]
    plain = (await client.post('/api/plans', json={'name': 'not a template', 'steps': steps})).json()
    assert plain['is_template'] is False
    plan = (await client.post('/api/plans', json={'name': 'scheduled template', 'steps': steps, 'template': True})).json()
    assert plan['is_template'] is True
    host = (await client.post('/api/hosts', json={'name': 'template-host'})).json()
    schedule = await client.post('/api/schedules', json={'plan_id': plan['id'], 'host_id': host['id'], 'kind': 'cron', 'cron': '0 2 * * *', 'tz': 'Australia/Perth'})
    assert schedule.status_code == 201, schedule.text
    assert (await client.delete(f"/api/plans/{plan['id']}")).status_code == 204
    left = {p['id']: p for p in (await client.get('/api/plans')).json()}
    assert left[plan['id']]['is_template'] is False
    assert any(s['id'] == schedule.json()['id'] for s in (await client.get('/api/schedules')).json())
