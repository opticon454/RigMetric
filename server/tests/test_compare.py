from datetime import datetime, timedelta, timezone

import pytest
from psycopg.types.json import Jsonb

from app.agent_ws import Is_LegacyRun
from app.compare import Compare_Paired, Compare_Runs, Compare_Speed, Get_Standings
from app.dashboards import Get_CurrentMethods, Get_QualityMatches, Get_RankingPoints, Resolve_QualityHost
from app.db import MIGRATIONS
from tests.helpers import Add_TestRun
from tests.test_api import client


@pytest.mark.parametrize('kind,settings,legacy', [
    ('quality', {'test': 'quality.gsm8k', 'template_check': {}}, True),
    ('quality', {'test': 'quality.reasoning'}, True),
    ('quality', {'test': 'quality.reasoning', 'template_check': {}}, False),
    ('quality', {'test': 'quality.needle'}, True),
    ('quality', {'test': 'quality.needle', 'template_check': {}}, False),
    ('speed', {'test': 'speed.short'}, True),
    ('speed', {'test': 'speed.short', 'fixed_length': True}, False),
    ('load', {'test': 'load.coldstart'}, False),
    ('speed', {}, True),
])
def test_is_legacy_run(kind, settings, legacy):
    assert Is_LegacyRun(kind, settings) is legacy


async def test_legacy_migration_flags_existing_runs(pool):
    async with pool.connection() as conn:
        await conn.execute('CREATE TEMP TABLE runs (id int, kind text, status text) ON COMMIT DROP')
        await conn.execute("INSERT INTO runs VALUES (1, 'quality', 'complete'), (2, 'speed', 'running')")
        await conn.execute((MIGRATIONS / '016_Add-LegacyRuns.sql').read_text())
        await conn.execute("INSERT INTO runs (id, kind, status) VALUES (3, 'speed', 'complete')")
        rows = await (await conn.execute('SELECT legacy FROM runs ORDER BY id')).fetchall()
        assert rows == [{'legacy': True}, {'legacy': True}, {'legacy': False}]


def Outcomes(right, total=100):
    return {q: q < right for q in range(total)}


@pytest.mark.parametrize('a,b,verdict', [
    (Outcomes(90), Outcomes(90), 'equivalent'),
    (Outcomes(90), Outcomes(60), 'a better'),
    (Outcomes(82), Outcomes(78), 'too close to call'),
    (Outcomes(100), Outcomes(100), 'too close to call'),
    ({1: True}, {2: True}, 'not comparable'),
])
def test_paired_verdict(a, b, verdict):
    result = Compare_Paired(a, b)
    assert result['verdict'] == verdict
    if verdict == 'equivalent':
        assert result['ci95'] == pytest.approx([0.82, 1.22], abs=0.01)


@pytest.mark.parametrize('a,b,verdict', [
    ([100, 100], [100, 100], 'equivalent'),
    ([150, 150], [100, 100], 'a better'),
    ([100, 100], [150, 150], 'b better'),
    ([90, 110], [100, 100], 'too close to call'),
    ([100, None, 0, -1], [100, 100], 'not comparable'),
])
def test_speed_verdict(a, b, verdict):
    assert Compare_Speed(a, b)['verdict'] == verdict


@pytest.mark.parametrize('kind,changes,reason', [
    ('quality', {'status': 'invalid'}, 'did not count'),
    ('quality', {'legacy': True}, 'legacy'),
    ('quality', {'held': True}, 'held back until this machine'),
    ('quality', {'kind': 'speed'}, 'only two quality runs or two speed runs'),
    ('quality', {'summary': {'method_id': 'other'}}, 'different test versions'),
    ('speed', {'gpu_mode': 'another'}, 'same hardware'),
    ('speed', {'hardware': {'cpu': {'model': 'another'}}}, 'same hardware'),
    ('speed', {'settings': {'test': 'speed.context'}}, 'different tests'),
    ('speed', {'settings': {'prompt_tokens_target': 512}}, 'different tests'),
    ('speed', {'settings': {'output_tokens': 64}}, 'different tests'),
])
async def test_compare_refusals(kind, changes, reason):
    a = {'host_id': 'machine-a', 'kind': kind, 'status': 'complete', 'legacy': False, 'held': False, 'summary': {'method_id': 'v1'},
         'gpu_mode': 'gpu', 'hardware': {'cpu': {'model': 'cpu'}},
         'settings': {'test': 'speed.short', 'prompt_tokens_target': 256, 'output_tokens': 256}}
    b = {**a, **changes}
    if 'settings' in changes:
        b['settings'] = {**a['settings'], **changes['settings']}
    result = await Compare_Runs(None, a, b)
    assert result['verdict'] == 'not comparable' and reason in result['reason']


async def test_current_methods_count_results_break_ties_and_separate_thinking(pool):
    sets = ['method-popular', 'method-tie']
    now = datetime.now(timezone.utc)
    for name, method, rank, thinking, age in [
        (sets[0], 'popular', 2, 'off', 2), (sets[0], 'new', 1, 'off', 0), (sets[0], 'on-only', 3, 'on', 0),
        (sets[1], 'old', 1, 'off', 1), (sets[1], 'new', 1, 'off', 0),
    ]:
        for _ in range(rank):
            await Add_TestRun(pool, kind='quality', scores={name: 90}, finished=now - timedelta(days=age),
                              summary={'method_id': method, 'thinking': thinking})
    async with pool.connection() as conn:
        assert await Get_CurrentMethods(conn, (await Resolve_QualityHost(conn, 'H1'))['id'], sets) == ({sets[0]: 'popular', sets[1]: 'new'}, 2)
        assert await Get_CurrentMethods(conn, (await Resolve_QualityHost(conn, 'H1'))['id'], sets, 'on') == ({sets[0]: 'on-only'}, 0)


def test_a_few_longer_runs_do_not_unrank_every_other_setup():
    speed = {'id': 's', 'host_id': 'h', 'family': 'm', 'quantisation': 'Q4', 'engine': 'e', 'engine_version': '1', 'gpu_mode': 'GPU A', 'context': 1}

    def Get_Row(name, method, size, percent):
        return {**speed, 'run_id': method, 'set_name': name, 'method_id': method, 'question_count': size, 'percent': percent,
                'thinking': 'off', 'score_eligible': True, 'exclusion_reason': None, 'finished_at': None}

    rows = [Get_Row('tools', 'long', 500, 70), Get_Row('tools', 'short', 100, 80), Get_Row('coding', 'short', 100, 90)]
    matched = Get_QualityMatches(rows, speed, ['tools', 'coding'], {'tools': ('short', 100), 'coding': ('short', 100)}, 'off', 2)
    assert (matched['reason'], matched['score']) == ('direct', 85)


def test_ranking_uses_shared_tests_without_dropping_better_tested_setups():
    points = [{'family': name, 'members': [{}], 'quality_scores': scores} for name, scores in (
        ('a', {'tools': 80, 'coding': 90}), ('b', {'tools': 70, 'coding': 70}), ('c', {'tools': 90, 'coding': 100, 'needle': 20}), ('d', {'coding': 100}))]
    for _ in range(2):
        assert {p['family']: p['quality'] for p in Get_RankingPoints(points)} == {'a': 85, 'b': 70, 'c': 95}


async def Add_Answers(pool, run_id, right):
    async with pool.connection() as conn:
        async with conn.cursor() as cursor:
            await cursor.executemany(
                "INSERT INTO samples (run_id, seq, phase, ok, extra) VALUES (%s, %s, 'measured', true, %s)",
                [(run_id, q, Jsonb({'correct': correct})) for q, correct in Outcomes(right).items()])


@pytest.mark.parametrize('flag', ['legacy', 'held'])
async def test_unranked_runs_are_listed_but_excluded_from_dashboards_and_compare(client, flag):
    pool = client.app.state.pool
    family = f'archive-{flag}'
    speed = await Add_TestRun(pool, family=family, tps=100)
    excluded = await Add_TestRun(pool, family=family, tps=900)
    quality = await Add_TestRun(pool, kind='quality', family=family, tps=None, scores={'reasoning': 100},
                                summary={'method_id': f'archive-{flag}'})
    async with pool.connection() as conn:
        await conn.execute(f'UPDATE runs SET {flag} = true WHERE id = ANY(%s)', ([excluded, quality],))
        await conn.execute("INSERT INTO quality_scores (run_id, set_name, correct, total, percent) VALUES (%s, 'archive-only', 100, 100, 100)", (quality,))
        assert await Get_CurrentMethods(conn, (await Resolve_QualityHost(conn, 'H1'))['id'], ['archive-only']) == ({}, 0)
    ranked = await Add_TestRun(pool, kind='quality', family=f'ranked-{flag}', scores={'archive-only': 90},
                               summary={'method_id': f'archive-{flag}'})
    async with pool.connection() as conn:
        standings = await Get_Standings(conn, 'archive-only', host='H1')
        assert [p['id'] for p in standings['rows']] == [ranked]
        await conn.execute("DELETE FROM runs WHERE id = %s", (ranked,))
    rows = (await client.get(f'/api/runs?family={family}')).json()['runs']
    assert {r['id'] for r in rows if r[flag]} == {str(excluded), str(quality)}
    if flag == 'legacy':
        assert (await client.get(f'/api/runs?family={family}&legacy=false')).json()['total'] == 1
    tradeoff = (await client.get(f'/api/dashboards/tradeoff?host=H1&family={family}&sets=reasoning&min_sets=1')).json()
    assert tradeoff['points'] == []
    assert tradeoff['unscored'][0]['tps'] == 100
    ctx = (await client.get(f'/api/dashboards/context-scaling?family={family}')).json()
    assert [p['id'] for p in ctx['points']] == [str(speed)]
    hardware = (await client.get(f'/api/dashboards/hardware?family={family}')).json()
    assert hardware['rows'][0]['runs'] == 1 and hardware['rows'][0]['decode_tps'] == 100
    standings = (await client.get('/api/standings?host=H1&set=reasoning')).json()
    assert all(r['id'] != str(quality) for r in standings['rows'])
    verdict = (await client.get(f'/api/compare?ids={speed},{excluded}')).json()['runs'][1]['versus_first']
    assert verdict['verdict'] == 'not comparable'
    assert ('legacy' if flag == 'legacy' else 'held back') in verdict['reason']


async def test_compare_and_standings_routes(client):
    pool = client.app.state.pool
    best = await Add_TestRun(pool, kind='quality', family='rank-high', scores={'longcontext': 90}, summary={'method_id': 'ranking'})
    other = await Add_TestRun(pool, kind='quality', family='rank-low', scores={'longcontext': 60}, summary={'method_id': 'ranking'})
    await Add_Answers(pool, best, 90)
    await Add_Answers(pool, other, 60)
    comparison = (await client.get(f'/api/compare?ids={other},{best}')).json()
    assert 'versus_first' not in comparison['runs'][0]
    assert comparison['hosts'][0]['comparisons'][0]['verdict'] == 'b better'
    for query in ('', '?set=gsm8k', '?set=longcontext&thinking=maybe'):
        assert (await client.get(f'/api/standings{query}')).status_code == 422
    rows = (await client.get('/api/standings?host=H1&set=longcontext')).json()['rows']
    assert [(row['id'], row['versus_best']['verdict']) for row in rows] == [(str(best), 'best'), (str(other), 'a better')]


async def test_public_standings_exclude_smoke_and_tradeoff_uses_generated_sets(client):
    pool = client.app.state.pool
    ranked = await Add_TestRun(pool, kind='quality', family='public-full', scores={'mmlupro': 75},
                               summary={'method_id': 'public-full-method', 'public': True})
    counts = {'truncated': 12, 'unreadable': 7}
    async with pool.connection() as conn:
        await conn.execute('UPDATE quality_scores SET extra = %s WHERE run_id = %s', (Jsonb(counts), ranked))
    for name in ('public-smoke-a', 'public-smoke-b'):
        await Add_TestRun(pool, kind='quality', family=name, scores={'mmlupro': 100},
                          settings={'smoke': True}, summary={'method_id': 'public-smoke-method'})
    result = (await client.get('/api/standings?host=H1&set=mmlupro')).json()
    assert result['public_set_label'].startswith('Public set:')
    assert result['method_id'] == 'public-full-method'
    assert [row['id'] for row in result['rows']] == [str(ranked)]
    assert {key: result['rows'][0][key] for key in counts} == counts
    assert (await client.get(f'/api/runs/{ranked}')).json()['quality'][0]['extra'] == counts
    assert (await client.get(f'/api/compare?ids={ranked}')).json()['runs'][0]['quality'][0]['extra'] == counts
    assert (await client.get('/api/dashboards/tradeoff?host=H1&sets=mmlupro,coding')).json()['sets'] == ['coding']


async def test_recommendations_and_gpu_leaders_use_requested_thinking(client):
    pool = client.app.state.pool
    models = {'thinking-switch': (25, 95), 'thinking-steady': (60, 60)}
    for family, scores in models.items():
        await Add_TestRun(pool, family=family, tps=200, host='thinking-machine', gpu_mode='thinking-test', tags=['Thinking task'])
        for mode, score in zip(('off', 'on'), scores):
            await Add_TestRun(pool, kind='quality', family=family, host='thinking-machine', gpu_mode='thinking-test', scores={'tools': score, 'coding': score},
                              summary={'thinking': mode, 'method_id': f'recommendations-{mode}'})
    for mode, family, score in [('off', 'thinking-steady', 60), ('on', 'thinking-switch', 95)]:
        result = (await client.get(f'/api/dashboards/recommendations?host=thinking-machine&gpu_mode=thinking-test&thinking={mode}')).json()
        assert result['thinking'] == mode
        row = next(row for row in result['results'] if row['tag'] == 'Thinking task')
        assert row['best_quality']['quality'] == score
        assert result['leaders']['quality']['family'] == family
        gpu = next(row for row in result['gpu_leaders'] if row['gpu_mode'] == 'thinking-test')
        assert gpu['leader']['family'] == family
