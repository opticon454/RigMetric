import csv
import io

import pytest
from psycopg.types.json import Jsonb

from app.ai_chat import get_run
from tests.helpers import Add_TestRun
from tests.test_api import client


async def test_portal_separates_speed_conditions_and_uses_typical_speed(client):
    pool = client.app.state.pool
    base = dict(family='setup-test', host='setup-machine', tags=('Coding',))
    low = await Add_TestRun(pool, **base, tps=15.78, gpu_mode='RTX 3080')
    high = await Add_TestRun(pool, **base, tps=135.07, gpu_mode='NVIDIA GeForce RTX 3080')
    alt = await Add_TestRun(pool, **base, tps=125, gpu_mode='RTX 3080')
    baseline = await Add_TestRun(pool, **(base | {'tags': ('Coding', 'speculation:off', 'gpu-placement-audit', 'smoke-test')}),
                                 tps=116.63, gpu_mode='NVIDIA GeForce RTX 3080')
    other_gpu = await Add_TestRun(pool, **base, tps=130, gpu_mode='RTX 3080', settings={'gpus': {'uuids': ['GPU-b']}})
    other_context = await Add_TestRun(pool, **base, tps=140, gpu_mode='RTX 3080')
    ladder = await Add_TestRun(pool, **base, tps=150, gpu_mode='RTX 3080', settings={'test': 'speed.context'})
    thin = await Add_TestRun(pool, **base, tps=300, gpu_mode='RTX 3080', speed_samples=1)
    async with pool.connection() as conn:
        await conn.execute("UPDATE runs SET engine_version = 'old-build' WHERE id = %s", (low,))
        await conn.execute("UPDATE runs SET context = 32768 WHERE id = %s", (other_context,))
        await conn.execute("UPDATE runs SET hardware = %s WHERE id = ANY(%s)",
                           (Jsonb({'gpus': [{'name': 'NVIDIA RTX 3080', 'uuid': 'GPU-a'}]}),
                            [low, high, alt, baseline, other_context, ladder, thin]))

    result = (await client.get('/api/dashboards/tradeoff', params={'host': base['host']})).json()
    points = result['unscored']
    assert sorted(p['tps'] for p in points) == pytest.approx([15.78, 116.63, 130, 130.035, 140])
    repeat = next(p for p in points if p['runs'] == 2)
    assert {r['id'] for r in repeat['members'][0]['speed_runs']} == {str(high), str(alt)}
    assert not repeat['rankable']
    assert 75.425 not in [p['tps'] for p in points]
    assert {p['run_id'] for p in points}.issuperset(map(str, (low, baseline, other_gpu, other_context)))
    compare = (await client.get('/api/compare', params={'ids': f'{low},{high}'})).json()
    assert compare['runs'][1]['versus_first']['verdict'] == 'not comparable'
    explore = (await client.get('/api/dashboards/context-scaling', params={'family': base['family']})).json()
    by_id = {p['id']: p['series'] for p in explore['points']}
    assert by_id[str(ladder)] != by_id[str(alt)]
    assert by_id[str(high)] == by_id[str(alt)] != by_id[str(other_gpu)]
    assert str(thin) not in by_id
    recs = (await client.get('/api/dashboards/recommendations', params={'host': base['host']})).json()
    assert [row['tag'] for row in recs['results']] == ['Coding']


async def test_quality_match_order_and_size_and_request_limit(client):
    pool = client.app.state.pool
    host = 'quality-size-machine'
    for family in ('exact', 'other-context', 'other-card', 'failed-requests'):
        await Add_TestRun(pool, family=family, host=host, gpu_mode='RTX 3080')
    async def Add_Quality(family, score, *, engine='Momoe', gpu='NVIDIA RTX 3080', size=100, errors=0, context=None):
        run_id = await Add_TestRun(pool, kind='quality', family=family, host=host, engine=engine, gpu_mode=gpu,
                                   summary={'total': size, 'truncated': 21, 'errors': errors, 'method_id': f'method-{size}'},
                                   scores={'reasoning': score})
        async with pool.connection() as conn:
            await conn.execute('UPDATE runs SET context = %s WHERE id = %s', (context, run_id))
            await conn.execute('UPDATE quality_scores SET total = %s, correct = %s WHERE run_id = %s',
                               (size, score * size // 100, run_id))
        return str(run_id)

    await Add_Quality('exact', 80, size=500)
    small = await Add_Quality('exact', 10)
    context = await Add_Quality('other-context', 70, context=16384)
    farther = await Add_Quality('other-context', 90, gpu='RTX 3090')
    card = await Add_Quality('other-card', 92, gpu='RTX 3090', size=500)
    await Add_Quality('failed-requests', 95, errors=3)
    result = (await client.get('/api/dashboards/tradeoff', params={'host': host, 'sets': 'reasoning', 'min_sets': 1})).json()
    exact, = result['points']
    assert exact['quality'] == 10 and exact['related_quality']['sources'][0]['run_id'] == small
    related = {p['family']: p['related_quality'] for p in result['unscored']}
    assert related['other-context']['differences'] == ['context']
    assert related['other-context']['sources'][0]['run_id'] == context
    assert related['other-card']['reason'] == 'other_gpu' and related['other-card']['sources'][0]['run_id'] == card
    assert related['failed-requests']['reason'] == 'ineligible'
    standings = (await client.get('/api/standings', params={'host': host, 'set': 'reasoning'})).json()
    assert {(r['id'], r['total']) for r in standings['rows']} == {(run, 100) for run in (small, context, farther)}


@pytest.mark.parametrize('status', ['interrupted', 'invalid', 'failed', 'unsupported'])
async def test_non_results_keep_metadata_without_score_or_speed(client, status):
    pool = client.app.state.pool
    run = await Add_TestRun(pool, family=f'bad-{status}', status=status, kind='quality',
                           scores={'reasoning': 55}, settings={'size': 100, 'test': 'quality.reasoning'},
                           summary={'thinking': 'off', 'method_id': 'test-v1'})
    detail = (await client.get(f'/api/runs/{run}')).json()
    assert all(q['percent'] is None for q in detail['quality'])
    assert all(value is None for value in detail['stats'].values())
    assert 'medians' not in detail['run']['summary']
    assert detail['run']['test'] == 'quality.reasoning'
    ai_detail = await get_run(str(run), client.app.state)
    assert ai_detail['quality'] == detail['quality']
    assert ai_detail['stats'] == detail['stats']
    rows = (await client.get('/api/runs', params={'family': f'bad-{status}'})).json()
    assert rows['runs'][0]['score'] is None
    export = await client.get('/api/export/runs.csv', params={'family': f'bad-{status}'})
    row, = csv.DictReader(io.StringIO(export.text))
    assert (row['test'], row['size'], row['score'], row['method_id'], row['thinking'], row['sample_count']) == (
        'quality.reasoning', '100', '', 'test-v1', 'off', '0')
    assert row['decode_tokens_per_second'] == ''


async def test_bulk_annotations_are_reversible_searchable_and_audited(client):
    pool = client.app.state.pool
    speed = await Add_TestRun(pool, family='annotated', host='annotation-machine')
    note_only = await Add_TestRun(pool, family='note-only', host='annotation-machine')
    async with pool.connection() as conn:
        host = (await (await conn.execute('SELECT host_id FROM runs WHERE id = %s', (speed,))).fetchone())['host_id']
        job = (await (await conn.execute("INSERT INTO jobs (host_id, created_by) VALUES (%s, 'benchmark operator') RETURNING id", (host,))).fetchone())['id']
        await conn.execute('UPDATE runs SET job_id = %s WHERE id = %s', (job, speed))
    endpoint = '/api/runs/annotations'
    result = await client.patch(endpoint, json=[
        {'id': str(speed), 'exclusion_reason': 'GPU selection uncertain', 'note': 'Recheck after the next run'},
        {'id': str(note_only), 'note': 'First measurement'},
    ])
    assert result.status_code == 200
    listed = (await client.get('/api/runs', params={'user': 'benchmark oper', 'excluded': 'true'})).json()
    assert [r['id'] for r in listed['runs']] == [str(speed)]
    export = (await client.get('/api/export/runs.json', params={'user': 'benchmark oper'})).json()
    assert export[0]['exclusion_reason'] == listed['runs'][0]['exclusion_reason'] == 'GPU selection uncertain'
    assert export[0]['note'] == 'Recheck after the next run'
    tradeoff = (await client.get('/api/dashboards/tradeoff', params={'host': 'annotation-machine'})).json()
    assert {p['run_id'] for p in tradeoff['unscored']} == {str(note_only)}
    assert (await client.patch(endpoint, json=[{'id': str(speed), 'exclusion_reason': None}])).status_code == 200
    detail = (await client.get(f'/api/runs/{speed}')).json()['run']
    assert detail['exclusion_reason'] is None and detail['note'] == export[0]['note']
    async with pool.connection() as conn:
        audit = await (await conn.execute("SELECT detail FROM audit_log WHERE target = %s AND action = 'run.annotations' ORDER BY id", (str(speed),))).fetchall()
    assert [e['detail']['after']['exclusion_reason'] for e in audit] == ['GPU selection uncertain', None]
