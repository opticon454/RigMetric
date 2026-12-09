import json

from app import db, importer, stats


def test_summary_matches_known_values():
    s = stats.Get_Summary([1, 2, 3, 4, 5])
    assert (s['avg'], s['min'], s['max'], s['p50']) == (3, 1, 5, 3)
    assert abs(s['std'] - 1.5811388) < 1e-6 and abs(s['p90'] - 4.6) < 1e-9
    assert stats.Get_Summary([]) is None
    assert stats.Get_Summary([550] * 4)['std'] == 0
    assert stats.Get_Summary([7])['std'] == 0


async def test_migrations_are_idempotent(database_url):
    assert await db.Invoke_Migrations(database_url) == []


async def test_import_speed_quality_agent_and_evidence(pool, tmp_path):
    (tmp_path / 'Measure-a.json').write_text(json.dumps({
        'family': 'qwen36', 'gpu_mode': 'a5000', 'status': 'complete', 'engine': 'Momoe', 'quantisation': 'UD-Q4_K_XL', 'context': 8192,
        'model_tags': ['Coding'], 'recorded_at': '2026-10-30T06:23:32+08:00', 'hardware': {'host': 'H1'},
        'runs': [{'prompt': 'x' * 100, 'metrics': {'prompt_tokens': 256, 'prompt_ms': 400.0, 'generated_tokens': 128, 'decode_ms': 600.0,
                                                    'request_seconds': 1.0, 'prefill_tokens_per_second': 640, 'decode_tokens_per_second': 213}}],
        'medians': {'decode_tokens_per_second': 213}}))
    (tmp_path / 'Test-Quality-x-y.json').write_text(json.dumps({
        'sets': {'gsm8k': {'correct': 9, 'total': 10, 'percent': 90.0}}, 'template_sha256': 'z', 'model_family': 'x', 'quantisation': 'y'}))
    (tmp_path / 'agent.json').write_text(json.dumps({'cli': 'claude', 'task': 'fix-bug', 'passed': True, 'quant': 'q', 'seconds': 5}))
    (tmp_path / 'Get-Plan.json').write_text('{"plan": true}')
    (tmp_path / 'broken.json').write_text('{not json')
    counts = await importer.Import_Results(pool, tmp_path)
    assert counts['imported'] == 3 and counts['evidence'] == 2 and counts['failed'] == 0
    again = await importer.Import_Results(pool, tmp_path)
    assert again['imported'] == 0 and again['existing'] == 3
    async with pool.connection() as conn:
        run = await (await conn.execute("SELECT * FROM runs WHERE kind = 'speed' AND family = 'qwen36'")).fetchone()
        assert run['family'] == 'qwen36' and run['tags'] == ['Coding'] and run['prompt_tokens'] == 256
        assert 'x' * 50 not in json.dumps(run['raw'])   # bulk removed from the copy, original file untouched
        sample = await (await conn.execute('SELECT * FROM samples WHERE run_id = %s', (run['id'],))).fetchone()
        assert sample['ttft_ms'] == 400.0 and sample['latency_ms'] == 1000.0 and abs(sample['itl_ms'] - 600 / 128) < 1e-9
        quality = await (await conn.execute('SELECT percent FROM quality_scores q JOIN runs r ON r.id = q.run_id WHERE r.family = %s', ('x',))).fetchone()
        assert quality['percent'] == 90.0


async def test_quality_kind_rules_family_map_and_interrupted_saves(pool, tmp_path):
    full = {'sets': {'gsm8k': {'correct': 9, 'total': 10, 'percent': 90.0}, 'mmlu': {'correct': 8, 'total': 10, 'percent': 80.0}}, 'template_sha256': 'z', 'quantisation': 'Q9'}
    (tmp_path / 'flashrun').mkdir()
    (tmp_path / 'flashrun' / 'Q9.json').write_text(json.dumps(full))
    (tmp_path / 'Save-Interrupted-1').mkdir()
    (tmp_path / 'Save-Interrupted-1' / 'Test-Quality-p-q9.json').write_text(json.dumps({**full, 'model_family': 'p'}))
    (tmp_path / 'Get-QuestionSubsets.json').write_text(json.dumps({'sets': {}, 'template_sha256': 'z'}))   # no quantisation: not a result
    counts = await importer.Import_Results(pool, tmp_path, [{'path': '^flashrun/', 'family': 'mapped-family'}])
    assert counts['imported'] == 2 and counts['evidence'] == 1
    async with pool.connection() as conn:
        rows = {r['source_path']: r for r in await (await conn.execute("SELECT * FROM runs WHERE source_path IN ('flashrun/Q9.json', 'Save-Interrupted-1/Test-Quality-p-q9.json')")).fetchall()}
    assert rows['flashrun/Q9.json']['family'] == 'mapped-family' and rows['flashrun/Q9.json']['status'] == 'complete'
    assert rows['Save-Interrupted-1/Test-Quality-p-q9.json']['status'] == 'interrupted'
