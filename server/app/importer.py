"""Import the original benchmark result files (Measure-*.json, Test-Quality-*.json, agent runs) into PostgreSQL.

The files on disk stay the evidence and are never modified. Each file maps to one run keyed by its relative path, so re-importing is safe.
Anything that is not a recognised result is recorded in `evidence` instead of being dropped.
"""
import hashlib
import json
import math
import pathlib
import re
import statistics
from datetime import datetime

from psycopg.types.json import Jsonb

DROP_KEYS = {'prompt', 'request', 'response', 'raw_response', 'last_response'}

LOCAL_BENCH_SUITE = 'local_bench'
LOCALBENCH_SMB_SUITE = 'localbench_smb'
LOCAL_BENCH_TASK_IDS = ('speed-tps', 'reasoning-apples', 'reasoning-syllogisms', 'coding-palindrome', 'coding-bug', 'instruction-countries',
                        'instruction-translation', 'context-reading', 'creative-haiku')
LOCALBENCH_SMB_TASK_IDS = ('01_email_triage', '02_business_writing', '03_company_docs', '04_voice_commands', '05_team_chat', '06_data_filtering',
                           '07_business_formulas', '08_process_automation', '09_task_routing')
LOCAL_BENCH_UPSTREAM = {'source': 'https://github.com/satiricalguru/Local-Bench', 'commit': 'c3c80b713ca9c74dbc8c6b8acd6e987d8a8ed3ad',
                        'licence': 'MIT'}
LOCALBENCH_SMB_UPSTREAM = {'source': 'https://github.com/atxatlarge-code/localbench-smb', 'commit': '01b73ecaae4ab681a99b3771e54a5250ae905899',
                           'licence': 'MIT', 'format': 'pinned wrapper'}
EXCLUDED_STATUSES = frozenset({'withdrawn', 'incomplete', 'interrupted', 'failed', 'error', 'cancelled', 'running'})


def Get_Timestamp(text):
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def Remove_Bulk(value):
    """Copy a record without the big prompt and response bodies; the original file keeps them."""
    if isinstance(value, dict):
        return {k: Remove_Bulk(v) for k, v in value.items() if k not in DROP_KEYS}
    if isinstance(value, list):
        return [Remove_Bulk(v) for v in value]
    return value


def Get_Smb_Entry(record):
    """Return the single SMB entry when the record is the LocalBench SMB wrapper list, else None."""
    if not (isinstance(record, list) and len(record) == 1) or not isinstance(record[0], dict):
        return None
    entry = record[0]
    if not all(k in entry for k in ('model', 'split', 'cases_evaluated')):
        return None
    tracks = [t for t in LOCALBENCH_SMB_TASK_IDS if t in entry]
    return entry if len(tracks) >= 1 else None


def Get_Kind(record):
    if isinstance(record, dict):
        if 'sets' in record and 'template_sha256' in record and 'quantisation' in record:
            return 'quality'
        if 'cli' in record and 'task' in record and 'passed' in record:
            return 'agent'
        if {'family', 'gpu_mode', 'status'} <= record.keys():
            return 'speed'
        settings = record.get('settings')
        if isinstance(settings, dict) and settings.get('suite') == LOCAL_BENCH_SUITE and isinstance(record.get('cases'), list):
            return LOCAL_BENCH_SUITE
        return None
    if Get_Smb_Entry(record) is not None:
        return LOCALBENCH_SMB_SUITE
    return None


def Get_Median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def Get_Sample(seq, phase, metrics):
    """Map the harness metric names to sample columns. prompt_ms is the prompt-evaluation time, used as time to first token."""
    metrics = metrics or {}
    generated, decode_ms, seconds = metrics.get('generated_tokens'), metrics.get('decode_ms'), metrics.get('request_seconds')
    return {'seq': seq, 'phase': phase, 'ok': True, 'prompt_tokens': metrics.get('prompt_tokens'), 'output_tokens': generated,
            'ttft_ms': metrics.get('prompt_ms'), 'ttst_ms': None,
            'itl_ms': (decode_ms / generated) if decode_ms and generated else None,
            'latency_ms': seconds * 1000 if seconds is not None else None,
            'prefill_tps': metrics.get('prefill_tokens_per_second'), 'decode_tps': metrics.get('decode_tokens_per_second'),
            'extra': {'ttft_source': 'prompt_ms', 'cached_tokens': metrics.get('cached_tokens'), 'end_to_end_tps': metrics.get('end_to_end_tokens_per_second')}}


def Convert_Speed(record, rel):
    runs = record.get('runs') or []
    samples = [Get_Sample(i, 'measured', r.get('metrics')) for i, r in enumerate(runs)]
    if record.get('warmup'):
        warm = record['warmup'] if isinstance(record['warmup'], list) else [record['warmup']]
        samples += [Get_Sample(-1 - i, 'warmup', w.get('metrics')) for i, w in enumerate(warm)]
    hardware = record.get('hardware') or {}
    settings_keys = ['temperature', 'output_limit', 'reasoning_effort', 'thinking_requested', 'thinking_enabled', 'parallel', 'prompt_repeats',
                     'measured_runs', 'warmup_short', 'requested_gpu_uuids', 'backend', 'variant', 'variant_flags', 'settings']
    run = {'kind': 'speed', 'status': record.get('status') or 'unknown', 'host_name': hardware.get('host'), 'engine': record.get('engine'),
           'engine_version': record.get('engine_version'), 'family': record.get('family'), 'model': record.get('model'),
           'quantisation': record.get('quantisation'), 'gpu_mode': record.get('gpu_mode'), 'context': record.get('context'),
           'prompt_tokens': Get_Median(s['prompt_tokens'] for s in samples if s['phase'] == 'measured'),
           'tags': record.get('model_tags') or [], 'started_at': Get_Timestamp(record.get('recorded_at')),
           'finished_at': Get_Timestamp(record.get('finished_at')), 'settings': {k: record[k] for k in settings_keys if k in record},
           'hardware': hardware, 'summary': {'medians': record.get('medians') or {}, 'measured_runs': len(runs), 'error': record.get('error'),
                                              'failure_reason': record.get('failure_reason'), 'model_label': record.get('model_label')},
           'raw': Remove_Bulk(record), 'source_path': rel}
    if run['prompt_tokens'] is not None:
        run['prompt_tokens'] = int(run['prompt_tokens'])
    return run, samples, []


def Apply_FamilyMap(rel, family, family_map):
    """Older quality files name only the quantisation. A mapping of path patterns to model families lets them join the speed results."""
    for rule in family_map or []:
        if re.search(rule['path'], rel):
            return rule['family']
    return family


def Convert_Quality(record, rel, name, family_map=None):
    scores, total_correct, total = [], 0, 0
    for set_name, data in (record.get('sets') or {}).items():
        correct, count = data.get('correct'), data.get('total')
        if correct is None or not count:
            continue
        scores.append({'set_name': set_name, 'correct': correct, 'total': count, 'percent': data.get('percent', 100.0 * correct / count),
                       'extra': {k: data.get(k) for k in ('errors', 'truncated', 'seconds', 'ci95', 'questions_sha256') if k in data}})
        total_correct, total = total_correct + correct, total + count
    family = Apply_FamilyMap(rel, record.get('model_family') or name, family_map) if not record.get('model_family') else record['model_family']
    status = 'interrupted' if 'Interrupted' in rel else 'complete' if scores else 'incomplete'   # partial saves must not be scored as full runs
    run = {'kind': 'quality', 'status': status, 'host_name': None, 'engine': record.get('engine'),
           'engine_version': None, 'family': family, 'model': record.get('model_id'), 'quantisation': record.get('quantisation'),
           'gpu_mode': None, 'context': (record.get('configuration') or {}).get('context'), 'prompt_tokens': None,
           'tags': record.get('model_tags') or [], 'started_at': Get_Timestamp(record.get('started_at')),
           'finished_at': Get_Timestamp(record.get('updated_at')), 'settings': {'seed': record.get('seed'), 'template': record.get('template'),
                                                                                   'template_sha256': record.get('template_sha256'), 'configuration': record.get('configuration')},
           'hardware': {}, 'summary': {'correct': total_correct, 'total': total}, 'raw': None, 'source_path': rel}
    return run, [], scores


def Convert_Agent(record, rel):
    run = {'kind': 'agent', 'status': 'complete', 'host_name': None, 'engine': 'Momoe', 'engine_version': None, 'family': None, 'model': None,
           'quantisation': record.get('quant'), 'gpu_mode': None, 'context': record.get('context'), 'prompt_tokens': None, 'tags': [],
           'started_at': Get_Timestamp(record.get('recorded_at')), 'finished_at': Get_Timestamp(record.get('recorded_at')),
           'settings': {'cli': record.get('cli'), 'task': record.get('task'), 'config': record.get('config'), 'server_args': record.get('server_args')},
           'hardware': {}, 'summary': {k: record.get(k) for k in ('passed', 'seconds', 'timed_out', 'exit_code', 'tests_modified_by_agent')},
           'raw': Remove_Bulk({k: v for k, v in record.items() if k not in ('test_output_tail', 'cli_output_tail')}), 'source_path': rel}
    return run, [], []


def Test_Boolean(value):
    return isinstance(value, bool)


def Test_FiniteNumber(value):
    """True only for real ints and floats; bools are rejected so they never count as numbers."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def Get_ValidatedScore(value, label, high=100.0):
    if not Test_FiniteNumber(value) or not 0 <= value <= high:
        raise ValueError(f'{label}: score {value!r} is not a finite number in 0..{high:g}')
    return float(value)


def Get_ReferenceStatus(complete, sources, rel):
    """Withdrawn, incomplete and interrupted sources never become complete reference runs. Missing tasks give incomplete, not a scored winner."""
    for source in sources:
        status = source.get('status') if isinstance(source, dict) else None
        if isinstance(status, str) and status.lower() in EXCLUDED_STATUSES:
            return status.lower()
    if 'withdrawn' in rel.lower():
        return 'withdrawn'
    if 'interrupted' in rel.lower():
        return 'interrupted'
    return 'complete' if complete else 'incomplete'


def Get_ReferenceSettings(suite, record, sidecar, upstream, split=None):
    if not isinstance(sidecar, dict) or not isinstance(sidecar.get('source_commit'), str) or not sidecar['source_commit'].strip():
        raise ValueError('Reference settings need the recorded port source commit')
    hardware = sidecar.get('hardware') if isinstance(sidecar.get('hardware'), dict) else {}
    settings = {'suite': suite, 'label': sidecar.get('label'), 'upstream': upstream,
                'port_source_commit': sidecar.get('source_commit'), 'run_settings': sidecar}
    if isinstance(record, dict) and isinstance(record.get('settings'), dict):
        settings['suite_settings'] = record['settings']
    if split is not None:
        settings['split'] = split
    return settings, hardware, sidecar


def Get_ComparisonKey(settings, split):
    """Group by suite, source and port pins, split and request settings; retain hardware separately."""
    sidecar = settings.get('run_settings') or {}
    suite_settings = {k: v for k, v in (settings.get('suite_settings') or {}).items() if k not in ('upstream', 'model', 'base_url_label')}
    profile = (sidecar.get('request_profiles') or {}).get(settings['suite']) or {}
    config = {'suite': settings['suite'], 'upstream_commit': (settings.get('upstream') or {}).get('commit'), 'split': split,
              'port_source_commit': settings.get('port_source_commit'), 'suite_settings': suite_settings,
              'profile': {k: profile.get(k) for k in ('requests', 'max_tokens', 'temperatures')},
              'test': {k: sidecar.get(k) for k in ('seed', 'levels', 'n', 'max_output_tokens', 'max_ctx_tokens', 'reasoning_effort',
                                                    'reasoning_budget')}}
    digest = hashlib.sha256(json.dumps(config, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
    return f"{settings['suite']}|{(settings.get('upstream') or {}).get('commit') or ''}|{split or ''}|{digest}"


def Get_ReferenceProvenance(upstream, sidecar, rel, recorded_as, model_alias=None):
    provenance = {'upstream': upstream, 'recorded_as': recorded_as, 'source_path': rel,
                  'port_source_commit': (sidecar or {}).get('source_commit'),
                  'engine_source_commit': ((sidecar or {}).get('hardware') or {}).get('engine_source_commit') if isinstance((sidecar or {}).get('hardware'), dict) else None}
    if model_alias:
        provenance['reported_model_alias'] = model_alias
    return provenance


def Get_TruncationMetadata(sidecar, suite):
    """Keep the harness truncation counters; they are preserved evidence, never recomputed."""
    sidecar = sidecar or {}
    profile = (sidecar.get('request_profiles') or {}).get(suite) or {}
    audit = sidecar.get('transport_audit') if isinstance(sidecar.get('transport_audit'), dict) else {}
    return {'request_profile': {k: profile.get(k) for k in ('requests', 'truncated_replies', 'empty_final_replies') if k in profile},
            'transport_audit': {k: audit.get(k) for k in ('http_requests', 'http_errors', 'truncated_replies', 'empty_final_replies') if k in audit}}


def Convert_LocalBench(record, rel, sidecar):
    """One quality run per Test-LocalBench.json; each of the 9 cases becomes its own quality_scores row. Scores are never recomputed."""
    cases = record.get('cases')
    if not isinstance(cases, list):
        raise ValueError(f'{rel}: local_bench cases missing')
    scores, seen = {}, set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError(f'{rel}: local_bench case is not an object')
        case_id = case.get('id')
        if case_id not in LOCAL_BENCH_TASK_IDS or not isinstance(case_id, str):
            raise ValueError(f'{rel}: unknown local_bench case id {case_id!r}')
        if case_id in seen:
            raise ValueError(f'{rel}: duplicate local_bench case id {case_id}')
        seen.add(case_id)
        if not Test_Boolean(case.get('passed')):
            raise ValueError(f'{rel}: {case_id} passed is not a bool')
        score = Get_ValidatedScore(case.get('score'), f'{rel}: {case_id}', high=1.0)
        scores[case_id] = (case, score)
    summary = record.get('summary') or {}
    overall = summary.get('overall') if isinstance(summary, dict) else None
    passed_count = sum(1 for case, _ in scores.values() if case['passed'])
    total_ok = isinstance(overall, dict) and type(overall.get('total')) is int and type(overall.get('passed')) is int \
        and overall.get('total') == len(cases) and overall.get('passed') == passed_count
    if not total_ok:
        raise ValueError(f'{rel}: local_bench summary overall does not match the cases')
    upstream = record['settings'].get('upstream')
    if not isinstance(upstream, dict) or not isinstance(upstream.get('commit'), str) or not upstream['commit'].strip():
        raise ValueError(f'{rel}: missing Local-Bench upstream source pin')
    if upstream.get('source') != LOCAL_BENCH_UPSTREAM['source']:
        raise ValueError(f"{rel}: unexpected local_bench upstream {upstream.get('source')!r}")
    complete = len(scores) == len(LOCAL_BENCH_TASK_IDS) and all(cid in scores for cid in LOCAL_BENCH_TASK_IDS)
    status = Get_ReferenceStatus(complete, [record, sidecar], rel)
    settings, hardware, sidecar_data = Get_ReferenceSettings(LOCAL_BENCH_SUITE, record, sidecar, upstream)
    settings['comparison_key'] = Get_ComparisonKey(settings, None)
    model = (sidecar or {}).get('model') or record['settings'].get('model')
    counts = record.get('summary', {}).get('counts') or {}
    run = {'kind': 'quality', 'status': status, 'host_name': None, 'engine': hardware.get('engine'), 'engine_version': None,
           'family': None, 'model': model, 'quantisation': None, 'gpu_mode': None, 'context': record['settings'].get('max_ctx_tokens'),
           'prompt_tokens': None, 'tags': [], 'started_at': Get_Timestamp((sidecar or {}).get('started')),
           'finished_at': Get_Timestamp((sidecar or {}).get('finished')), 'settings': settings, 'hardware': hardware,
           'summary': {'correct': sum(1 for case, _ in scores.values() if case.get('passed')), 'total': len(scores),
                       'model_label': (sidecar or {}).get('label'), 'truncation': Get_TruncationMetadata(sidecar_data, LOCAL_BENCH_SUITE),
                       'reply_counts': {k: counts.get(k) for k in ('empty_replies', 'truncated_replies') if k in counts}},
           'raw': record, 'source_path': rel}
    quality = []
    for task_id in LOCAL_BENCH_TASK_IDS:
        if task_id not in scores:
            continue
        case, score = scores[task_id]
        extra = {'suite': LOCAL_BENCH_SUITE, 'task_id': task_id, 'metric': score, 'pillar': case.get('pillar'),
                 'informational': task_id == 'speed-tps', 'case': case,
                 'provenance': Get_ReferenceProvenance(upstream, sidecar_data, rel, 'local_bench suite settings upstream'),
                 'comparison_key': settings['comparison_key']}
        quality.append({'set_name': task_id, 'correct': int(case['passed']), 'total': 1, 'percent': score * 100.0, 'extra': extra})
    return run, [], quality


def Convert_LocalBenchSmb(record, rel, sidecar):
    """One quality run per Test-LocalBenchSmb.json; each of the 9 tracks becomes one row. The track score is the upstream weighted score and is never recomputed from case scores."""
    entry = Get_Smb_Entry(record)
    if entry is None:
        raise ValueError(f'{rel}: SMB record is not a single-element wrapper list')
    if not isinstance(entry.get('model'), str) or not isinstance(entry.get('split'), str):
        raise ValueError(f'{rel}: SMB model/split missing')
    cases_evaluated = entry.get('cases_evaluated')
    if type(cases_evaluated) is not int or cases_evaluated <= 0:
        raise ValueError(f'{rel}: SMB cases_evaluated is not a positive int')
    cases_evaluated = int(cases_evaluated)
    present = [t for t in LOCALBENCH_SMB_TASK_IDS if t in entry]
    tracks = {}
    for task_id in present:
        track = entry[task_id]
        if not isinstance(track, dict) or not isinstance(track.get('cases'), list) or not track['cases']:
            raise ValueError(f'{rel}: {task_id} track or cases malformed')
        score = Get_ValidatedScore(track.get('score'), f'{rel}: {task_id} track score')
        if 'passed' in track and not Test_Boolean(track['passed']):
            raise ValueError(f'{rel}: {task_id} track passed is not a bool')
        seen_ids = set()
        for case in track['cases']:
            if not isinstance(case, dict) or not isinstance(case.get('id'), str):
                raise ValueError(f'{rel}: {task_id} case id malformed')
            if case['id'] in seen_ids:
                raise ValueError(f'{rel}: duplicate case id {case["id"]}')
            seen_ids.add(case['id'])
            Get_ValidatedScore(case.get('score'), f'{rel}: {task_id} {case["id"]} score')
            if not Test_Boolean(case.get('passed')):
                raise ValueError(f'{rel}: {task_id} {case["id"]} passed is not a bool')
        cases_passed = track.get('cases_passed')
        passed_count = sum(1 for case in track['cases'] if case['passed'])
        if not (isinstance(cases_passed, str) and cases_passed == f'{passed_count}/{len(track["cases"])}'):
            raise ValueError(f'{rel}: {task_id} cases_passed {cases_passed!r} does not match passed booleans {passed_count}/{len(track["cases"])}')
        tracks[task_id] = (track, score, passed_count)
    total = sum(len(track['cases']) for track, _, _ in tracks.values())
    if total != cases_evaluated:
        raise ValueError(f'{rel}: SMB case totals {total} do not match cases_evaluated {cases_evaluated}')
    upstream = LOCALBENCH_SMB_UPSTREAM
    complete = len(present) == len(LOCALBENCH_SMB_TASK_IDS) and total == cases_evaluated
    status = Get_ReferenceStatus(complete, [entry, sidecar], rel)
    settings, hardware, sidecar_data = Get_ReferenceSettings(LOCALBENCH_SMB_SUITE, record, sidecar, upstream, split=entry['split'])
    settings['comparison_key'] = Get_ComparisonKey(settings, entry['split'])
    model = (sidecar or {}).get('model') or entry['model']
    run = {'kind': 'quality', 'status': status, 'host_name': None, 'engine': hardware.get('engine'), 'engine_version': None,
           'family': None, 'model': model, 'quantisation': None, 'gpu_mode': None,
           'context': (sidecar or {}).get('max_ctx_tokens'), 'prompt_tokens': None, 'tags': [],
           'started_at': Get_Timestamp((sidecar or {}).get('started')), 'finished_at': Get_Timestamp((sidecar or {}).get('finished')),
           'settings': settings, 'hardware': hardware,
           'summary': {'correct': sum(p for _, _, p in tracks.values()), 'total': total,
                       'cases_evaluated': cases_evaluated, 'model_label': (sidecar or {}).get('label'),
                       'smb_overall_score': entry.get('overall_score'), 'smb_ops_score': entry.get('smb_ops_score'),
                       'strict_reliability_score': entry.get('strict_reliability_score'), 'harmony_metrics': entry.get('harmony_metrics'),
                       'truncation': Get_TruncationMetadata(sidecar_data, LOCALBENCH_SMB_SUITE)},
           'raw': record, 'source_path': rel}
    quality = []
    for task_id in LOCALBENCH_SMB_TASK_IDS:
        if task_id not in tracks:
            continue
        track, score, passed_count = tracks[task_id]
        extra = {'suite': LOCALBENCH_SMB_SUITE, 'task_id': task_id, 'split': entry['split'], 'metric': None,
                 'score_source': 'upstream weighted track score; never recomputed from case scores because the upstream aggregation uses custom weights',
                 'track_metrics': {k: v for k, v in track.items() if k != 'cases'},
                 'cases': track['cases'], 'track_passed': track.get('passed'), 'cases_passed': track.get('cases_passed'),
                 'elapsed_s': track.get('elapsed_s'), 'tok_per_s': track.get('tok_per_s'),
                 'security_score': track.get('security_score'), 'secure_pass_at_1': track.get('secure_pass_at_1'),
                 'provenance': Get_ReferenceProvenance(upstream, sidecar_data, rel, 'pinned wrapper', model_alias=entry['model']),
                 'comparison_key': settings['comparison_key']}
        extra = {k: v for k, v in extra.items() if v is not None}
        quality.append({'set_name': task_id, 'correct': passed_count, 'total': len(track['cases']), 'percent': score, 'extra': extra})
    return run, [], quality


def Read_Record(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, OSError, UnicodeDecodeError):
        return None


async def Save_Run(conn, run, samples, scores):
    row = await (await conn.execute(
        """INSERT INTO runs (kind, status, source, source_path, host_name, engine, engine_version, family, model, quantisation, gpu_mode, context,
                             prompt_tokens, tags, started_at, finished_at, settings, hardware, summary, raw, legacy)
           VALUES (%(kind)s, %(status)s, 'import', %(source_path)s, %(host_name)s, %(engine)s, %(engine_version)s, %(family)s, %(model)s,
                   %(quantisation)s, %(gpu_mode)s, %(context)s, %(prompt_tokens)s, %(tags)s, %(started_at)s, %(finished_at)s, %(settings)s,
                   %(hardware)s, %(summary)s, %(raw)s, true)
           ON CONFLICT (source_path) DO NOTHING RETURNING id""",
        {**run, 'settings': Jsonb(run['settings']), 'hardware': Jsonb(run['hardware']), 'summary': Jsonb(run['summary']),
         'raw': Jsonb(run['raw']) if run['raw'] is not None else None})).fetchone()
    if row is None:
        return False
    for s in samples:
        await conn.execute(
            """INSERT INTO samples (run_id, seq, phase, ok, prompt_tokens, output_tokens, ttft_ms, ttst_ms, itl_ms, latency_ms, prefill_tps, decode_tps, extra)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (row['id'], s['seq'], s['phase'], s['ok'], s['prompt_tokens'], s['output_tokens'], s['ttft_ms'], s['ttst_ms'], s['itl_ms'],
             s['latency_ms'], s['prefill_tps'], s['decode_tps'], Jsonb(s['extra'])))
    for q in scores:
        await conn.execute('INSERT INTO quality_scores (run_id, set_name, correct, total, percent, extra) VALUES (%s, %s, %s, %s, %s, %s)',
                           (row['id'], q['set_name'], q['correct'], q['total'], q['percent'], Jsonb(q['extra'])))
    return True


async def Import_Results(pool, root, family_map=None):
    """Walk `root` for result files. Returns counts; unreadable or unrecognised files go to `evidence`."""
    root = pathlib.Path(root).resolve()
    counts = {'imported': 0, 'existing': 0, 'evidence': 0, 'failed': 0}
    for path in sorted(root.rglob('*')):
        if not path.is_file() or path.name.startswith('.'):
            continue
        rel = path.relative_to(root).as_posix()
        record = Read_Record(path) if path.suffix == '.json' else None
        kind = Get_Kind(record)
        async with pool.connection() as conn:
            try:
                if kind is None:
                    await conn.execute('INSERT INTO evidence (path, kind, size_bytes) VALUES (%s, %s, %s) ON CONFLICT (path) DO NOTHING',
                                       (rel, path.suffix.lstrip('.') or 'file', path.stat().st_size))
                    counts['evidence'] += 1
                else:
                    if kind == 'speed':
                        converted = Convert_Speed(record, rel)
                    elif kind == 'quality':
                        converted = Convert_Quality(record, rel, path.stem.removeprefix('Test-Quality-'), family_map)
                    elif kind in (LOCAL_BENCH_SUITE, LOCALBENCH_SMB_SUITE):
                        sidecar = Read_Record(path.parent / 'Get-RunSettings.json')
                        if sidecar is None:
                            raise ValueError(f'{rel}: missing or unreadable Get-RunSettings.json sidecar')
                        converted = Convert_LocalBenchSmb(record, rel, sidecar) if kind == LOCALBENCH_SMB_SUITE else Convert_LocalBench(record, rel, sidecar)
                    else:
                        converted = Convert_Agent(record, rel)
                    counts['imported' if await Save_Run(conn, *converted) else 'existing'] += 1
                await conn.commit()
            except Exception as error:
                await conn.rollback()
                counts['failed'] += 1
                counts.setdefault('errors', []).append(f'{rel}: {error!r}')
    return counts
