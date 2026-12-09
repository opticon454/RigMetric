"""Canonical reference evidence remains separate from generic speed recommendations."""
import json
import pathlib
import shutil

import pytest
import pytest_asyncio

from app import importer
from tests.test_api import client

PANEL = pathlib.Path(__file__).parent / 'fixtures' / 'reference'


def Copy_ReferenceFiles(root):
    for profile in ('mid', 'large'):
        target = root / profile
        target.mkdir(parents=True)
        for name in ('Test-LocalBench.json', 'Test-LocalBenchSmb.json', 'Get-RunSettings.json'):
            shutil.copyfile(PANEL / profile / name, target / name)


@pytest_asyncio.fixture
async def reference_results(pool, tmp_path):
    root = tmp_path / 'reference'
    Copy_ReferenceFiles(root)
    counts = await importer.Import_Results(pool, tmp_path)
    yield root, counts
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM runs WHERE source_path LIKE 'reference/%'")
        await conn.execute("DELETE FROM evidence WHERE path LIKE 'reference/%'")
        await conn.commit()


async def test_canonical_import_preserves_scores_cases_settings_and_idempotence(pool, reference_results):
    root, counts = reference_results
    assert counts['imported'] == 4 and counts['failed'] == 0, counts
    again = await importer.Import_Results(pool, root.parent)
    assert again['imported'] == 0 and again['existing'] == 4 and again['failed'] == 0, again
    async with pool.connection() as conn:
        runs = await (await conn.execute("SELECT * FROM runs WHERE source_path LIKE 'reference/%' ORDER BY source_path")).fetchall()
        scores = await (await conn.execute("SELECT q.*, r.source_path FROM quality_scores q JOIN runs r ON r.id=q.run_id WHERE r.source_path LIKE 'reference/%'")).fetchall()
    assert len(runs) == 4 and len(scores) == 36
    assert sum(q['total'] for q in scores) == 198
    assert all(r['kind'] == 'quality' and r['status'] == 'complete' and r['family'] is None and r['quantisation'] is None for r in runs)
    for run in runs:
        settings = json.loads((root / run['source_path'].split('/')[1] / 'Get-RunSettings.json').read_text())
        assert run['model'] == settings['model'] and run['hardware'] == settings['hardware']
        assert 'reasoning_budget' in json.dumps(run['settings']) and run['raw']
    writing = next(q for q in scores if 'large/Test-LocalBenchSmb' in q['source_path'] and '02_business_writing' in q['set_name'])
    assert (writing['percent'], writing['correct'], writing['total']) == (75.6, 3, 10)
    bug = next(q for q in scores if 'large/Test-LocalBench.json' in q['source_path'] and 'coding-bug' in q['set_name'])
    assert (bug['percent'], bug['correct'], bug['total']) == (70, 1, 1)
    assert 'length' in json.dumps(bug['extra'])


async def test_archive_keeps_measured_profiles_out_of_recommendations(client, reference_results):
    tasks = (await client.get('/api/dashboards/reference-archive')).json()
    assert sum(t['suite'] == 'localbench_smb' for t in tasks) == 9
    assert sum(t['suite'] == 'local_bench' for t in tasks) == 9
    assert all(not t['profiles'] for t in tasks)
    assert next(t for t in tasks if t['task_id'] == 'speed-tps')['informational']
    archived = (await client.get('/api/runs?kind=quality&legacy=true')).json()['runs']
    runs = []
    for summary in archived:
        detail = (await client.get(f"/api/runs/{summary['id']}")).json()
        if (detail['run'].get('source_path') or '').startswith('reference/'):
            runs.append(detail)
    assert len(runs) == 4
    assert all(d['run']['settings'] and d['run']['hardware'] for d in runs)
    assert all(score['extra']['provenance'] for d in runs for score in d['quality'])
    docs = [q for d in runs for q in d['quality'] if q['extra']['task_id'] == '03_company_docs']
    assert [q['percent'] for q in docs] == [100, 100]
    assert len({q['extra']['comparison_key'] for q in docs}) == 2


async def test_empty_catalogue_and_excluded_profiles(client, reference_results):
    pool = client.app.state.pool
    async with pool.connection() as conn:
        await conn.execute("UPDATE runs SET status='withdrawn' WHERE source_path LIKE 'reference/%'")
        await conn.commit()
    tasks = (await client.get('/api/dashboards/reference-archive')).json()
    assert len(tasks) == 18
    assert all(not t['profiles'] for t in tasks)


@pytest.mark.parametrize('invalid', ['nonfinite', 'range', 'bool_score', 'count', 'duplicate', 'passed_type'])
async def test_malformed_reference_rejected_atomically(pool, tmp_path, invalid):
    record = json.loads((PANEL / 'mid' / 'Test-LocalBenchSmb.json').read_text())
    track = record[0]['01_email_triage']
    if invalid == 'nonfinite':
        track['score'] = float('nan')
    elif invalid == 'range':
        track['cases'][0]['score'] = 101
    elif invalid == 'bool_score':
        track['score'] = True
    elif invalid == 'count':
        track['cases_passed'] = '8/10'
    elif invalid == 'duplicate':
        track['cases'][1]['id'] = track['cases'][0]['id']
    else:
        track['cases'][0]['passed'] = 1
    folder = tmp_path / ('invalid-' + invalid)
    folder.mkdir()
    (folder / 'Test-LocalBenchSmb.json').write_text(json.dumps(record))
    shutil.copyfile(PANEL / 'mid' / 'Get-RunSettings.json', folder / 'Get-RunSettings.json')
    counts = await importer.Import_Results(pool, tmp_path)
    assert counts['imported'] == 0 and counts['failed'] == 1, counts
    async with pool.connection() as conn:
        row = await (await conn.execute('SELECT count(*) AS n FROM runs WHERE source_path=%s', (f'invalid-{invalid}/Test-LocalBenchSmb.json',))).fetchone()
    assert row['n'] == 0


@pytest.mark.parametrize('invalid', ['nonfinite', 'range', 'bool_score', 'count', 'duplicate', 'passed_type'])
async def test_malformed_local_bench_rejected(pool, tmp_path, invalid):
    record = json.loads((PANEL / 'mid' / 'Test-LocalBench.json').read_text())
    if invalid == 'nonfinite':
        record['cases'][0]['score'] = float('inf')
    elif invalid == 'range':
        record['cases'][0]['score'] = -0.1
    elif invalid == 'bool_score':
        record['cases'][0]['score'] = False
    elif invalid == 'count':
        record['summary']['overall']['total'] = 10
    elif invalid == 'duplicate':
        record['cases'][1]['id'] = record['cases'][0]['id']
    else:
        record['cases'][0]['passed'] = 1
    folder = tmp_path / ('local-invalid-' + invalid)
    folder.mkdir()
    (folder / 'Test-LocalBench.json').write_text(json.dumps(record))
    shutil.copyfile(PANEL / 'mid' / 'Get-RunSettings.json', folder / 'Get-RunSettings.json')
    counts = await importer.Import_Results(pool, tmp_path)
    assert counts['imported'] == 0 and counts['failed'] == 1, counts


async def test_incomplete_reference_does_not_rank(client, tmp_path):
    folder = tmp_path / 'reference' / 'incomplete'
    folder.mkdir(parents=True)
    record = json.loads((PANEL / 'mid' / 'Test-LocalBench.json').read_text())
    record['cases'].pop()
    record['summary']['overall']['total'] = 8
    record['summary']['overall']['passed'] = 8
    (folder / 'Test-LocalBench.json').write_text(json.dumps(record))
    shutil.copyfile(PANEL / 'mid' / 'Get-RunSettings.json', folder / 'Get-RunSettings.json')
    counts = await importer.Import_Results(client.app.state.pool, tmp_path)
    assert counts['imported'] == 1 and counts['failed'] == 0, counts
    async with client.app.state.pool.connection() as conn:
        row = await (await conn.execute("SELECT status FROM runs WHERE source_path='reference/incomplete/Test-LocalBench.json'")).fetchone()
        assert row['status'] == 'incomplete'
    try:
        tasks = (await client.get('/api/dashboards/reference-archive')).json()
        assert all(not task['profiles'] for task in tasks)
    finally:
        async with client.app.state.pool.connection() as conn:
            await conn.execute("DELETE FROM runs WHERE source_path='reference/incomplete/Test-LocalBench.json'")
            await conn.commit()


def test_comparison_keys_use_test_configuration_and_source_identity():
    import copy
    record = json.loads((PANEL / 'mid' / 'Test-LocalBench.json').read_text())
    sidecar = json.loads((PANEL / 'mid' / 'Get-RunSettings.json').read_text())
    base = importer.Convert_LocalBench(record, 'base/Test-LocalBench.json', sidecar)[0]['settings']['comparison_key']
    changed = copy.deepcopy(record)
    changed['settings']['model'] = 'another-measured-model'
    changed['settings']['base_url_label'] = 'Another measured model'
    other_sidecar = copy.deepcopy(sidecar)
    other_sidecar['model'] = 'another-measured-model'
    other_sidecar['label'] = 'Another measured model'
    other_sidecar['request_profiles']['local_bench']['truncated_replies'] = 7
    assert importer.Convert_LocalBench(changed, 'other/Test-LocalBench.json', other_sidecar)[0]['settings']['comparison_key'] == base
    for field, value in [('max_output_tokens', 1024), ('reasoning_budget', 64), ('source_commit', 'different-port-version')]:
        changed_sidecar = copy.deepcopy(sidecar)
        changed_sidecar[field] = value
        assert importer.Convert_LocalBench(record, 'other/Test-LocalBench.json', changed_sidecar)[0]['settings']['comparison_key'] != base
    changed = copy.deepcopy(record)
    changed['settings']['upstream']['commit'] = 'different-upstream-version'
    assert importer.Convert_LocalBench(changed, 'other/Test-LocalBench.json', sidecar)[0]['settings']['comparison_key'] != base
    smb = json.loads((PANEL / 'mid' / 'Test-LocalBenchSmb.json').read_text())
    first = importer.Convert_LocalBenchSmb(smb, 'base/Test-LocalBenchSmb.json', sidecar)[0]['settings']['comparison_key']
    smb[0]['split'] = 'private'
    assert importer.Convert_LocalBenchSmb(smb, 'other/Test-LocalBenchSmb.json', sidecar)[0]['settings']['comparison_key'] != first


@pytest.mark.parametrize('suite', ['local', 'smb'])
@pytest.mark.parametrize('source', ['record', 'sidecar', 'path'])
def test_withdrawn_reference_attempts_stay_excluded(suite, source):
    name = 'Test-LocalBench.json' if suite == 'local' else 'Test-LocalBenchSmb.json'
    record = json.loads((PANEL / 'mid' / name).read_text())
    sidecar = json.loads((PANEL / 'mid' / 'Get-RunSettings.json').read_text())
    rel = 'withdrawn/' + name if source == 'path' else 'normal/' + name
    if source == 'record':
        (record[0] if suite == 'smb' else record)['status'] = 'withdrawn'
    if source == 'sidecar':
        sidecar['status'] = 'withdrawn'
    convert = importer.Convert_LocalBench if suite == 'local' else importer.Convert_LocalBenchSmb
    assert convert(record, rel, sidecar)[0]['status'] == 'withdrawn'


async def test_archive_keeps_identical_comparison_profiles(client, reference_results):
    record = json.loads((PANEL / 'mid' / 'Test-LocalBench.json').read_text())
    sidecar = json.loads((PANEL / 'mid' / 'Get-RunSettings.json').read_text())
    converted = importer.Convert_LocalBench(record, 'reference/tied/Test-LocalBench.json', sidecar)
    async with client.app.state.pool.connection() as conn:
        assert await importer.Save_Run(conn, *converted)
        await conn.commit()
    tasks = (await client.get('/api/dashboards/reference-archive')).json()
    assert not next(t for t in tasks if t['task_id'] == 'reasoning-apples')['profiles']
    async with client.app.state.pool.connection() as conn:
        apples = await (await conn.execute(
            """SELECT q.percent, q.extra->>'comparison_key' AS comparison_key FROM quality_scores q JOIN runs r ON r.id = q.run_id
               WHERE r.legacy AND r.source_path LIKE 'reference/%' AND q.extra->>'task_id' = 'reasoning-apples'""")).fetchall()
    assert len(apples) == 3
    assert len({(q['percent'], q['comparison_key']) for q in apples}) == 2


@pytest.mark.parametrize('suite', ['local', 'smb'])
def test_missing_port_source_pin_is_rejected(suite):
    name = 'Test-LocalBench.json' if suite == 'local' else 'Test-LocalBenchSmb.json'
    record = json.loads((PANEL / 'mid' / name).read_text())
    sidecar = json.loads((PANEL / 'mid' / 'Get-RunSettings.json').read_text())
    sidecar.pop('source_commit')
    convert = importer.Convert_LocalBench if suite == 'local' else importer.Convert_LocalBenchSmb
    with pytest.raises(ValueError, match='port source commit'):
        convert(record, name, sidecar)


def test_missing_upstream_source_pin_is_rejected():
    record = json.loads((PANEL / 'mid' / 'Test-LocalBench.json').read_text())
    sidecar = json.loads((PANEL / 'mid' / 'Get-RunSettings.json').read_text())
    record['settings']['upstream'].pop('commit')
    with pytest.raises(ValueError, match='upstream source pin'):
        importer.Convert_LocalBench(record, 'Test-LocalBench.json', sidecar)
