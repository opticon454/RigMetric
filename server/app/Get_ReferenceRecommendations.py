"""Reference recommendations for the imported Local-Bench and LocalBench SMB suites.

Returns one entry per canonical task so the UI always has all 18 labels, with empty profiles when there is no data.
Only completed reference runs are queried; withdrawn, incomplete and interrupted sources stay excluded.
Every run row is retained (no averaging, no de-duplication). Best flags are set only within identical suite/source pin/split/test
configuration groups on a known machine. Hardware stays visible on each measured profile.
"""
from .queries import VALID_QUALITY_SQL

LOCAL_BENCH_SUITE = 'local_bench'
LOCALBENCH_SMB_SUITE = 'localbench_smb'

SMB_TASK_IDS = ('01_email_triage', '02_business_writing', '03_company_docs', '04_voice_commands', '05_team_chat', '06_data_filtering',
                '07_business_formulas', '08_process_automation', '09_task_routing')
LOCAL_BENCH_TASK_IDS = ('speed-tps', 'reasoning-apples', 'reasoning-syllogisms', 'coding-palindrome', 'coding-bug', 'instruction-countries',
                        'instruction-translation', 'context-reading', 'creative-haiku')

SMB_SOURCE = {'source': 'https://github.com/atxatlarge-code/localbench-smb', 'commit': '01b73ecaae4ab681a99b3771e54a5250ae905899',
              'licence': 'MIT', 'format': 'pinned wrapper'}
LOCAL_BENCH_SOURCE = {'source': 'https://github.com/satiricalguru/Local-Bench', 'commit': 'c3c80b713ca9c74dbc8c6b8acd6e987d8a8ed3ad',
                      'licence': 'MIT'}

INFORMATIONAL_TASK_IDS = frozenset({'speed-tps'})
SMB_METRIC = 'weighted track score (0-100)'
LOCAL_BENCH_METRIC = 'mean scorer (0-1)'

TASK_LABELS = {'01_email_triage': 'Email triage', '02_business_writing': 'Business writing', '03_company_docs': 'Company docs',
               '04_voice_commands': 'Voice commands', '05_team_chat': 'Team chat', '06_data_filtering': 'Data filtering',
               '07_business_formulas': 'Business formulas', '08_process_automation': 'Process automation', '09_task_routing': 'Task routing',
               'speed-tps': 'Speed (tokens per second)', 'reasoning-apples': 'Reasoning: apples', 'reasoning-syllogisms': 'Reasoning: syllogisms',
               'coding-palindrome': 'Coding: palindrome', 'coding-bug': 'Coding: bug fix', 'instruction-countries': 'Instruction: countries',
               'instruction-translation': 'Instruction: translation', 'context-reading': 'Context: reading', 'creative-haiku': 'Creative: haiku'}


def Get_FallbackComparisonKey(extra, row):
    """Missing comparison keys isolate each source path because its configuration is unknown."""
    provenance = extra.get('provenance') or {}
    upstream = provenance.get('upstream') or {}
    return f"{extra.get('suite') or ''}|{upstream.get('commit') or ''}|{extra.get('split') or ''}|{row.get('source_path') or ''}"


async def Get_ReferenceRecommendations(conn, host_id, quantisation='', model_family=''):
    """List the 18 canonical reference tasks with every completed profile row ranked inside its own comparison group."""
    rows = await (await conn.execute(
        """SELECT r.id AS run_id, r.source_path, r.model, r.engine, r.hardware, r.settings,
                  q.set_name, q.correct, q.total, q.percent, q.extra
           FROM runs r
           JOIN quality_scores q ON q.run_id = r.id
           WHERE r.host_id IS NOT DISTINCT FROM %s AND r.kind = 'quality' AND r.status = 'complete' AND NOT r.legacy AND NOT r.held AND r.exclusion_reason IS NULL AND """ + VALID_QUALITY_SQL + """
             AND q.extra->>'suite' IN (%s, %s)
             AND (%s = '' OR r.quantisation = ANY(%s)) AND (%s = '' OR r.model_family = ANY(%s))""",
        (host_id, LOCAL_BENCH_SUITE, LOCALBENCH_SMB_SUITE, quantisation, quantisation.split(','), model_family, model_family.split(',')))).fetchall()

    entries = []
    for task_id in SMB_TASK_IDS:
        entries.append({'suite': LOCALBENCH_SMB_SUITE, 'task_id': task_id, 'label': TASK_LABELS[task_id], 'metric': SMB_METRIC,
                        'informational': task_id in INFORMATIONAL_TASK_IDS, 'profiles': [], 'source': SMB_SOURCE})
    for task_id in LOCAL_BENCH_TASK_IDS:
        entries.append({'suite': LOCAL_BENCH_SUITE, 'task_id': task_id, 'label': TASK_LABELS[task_id], 'metric': LOCAL_BENCH_METRIC,
                        'informational': task_id in INFORMATIONAL_TASK_IDS, 'profiles': [], 'source': LOCAL_BENCH_SOURCE})
    by_key = {(e['suite'], e['task_id']): e for e in entries}
    groups = {}

    for row in rows:
        extra = row.get('extra') or {}
        suite = extra.get('suite')
        task_id = extra.get('task_id') or row.get('set_name')
        entry = by_key.get((suite, task_id))
        if entry is None:
            continue
        provenance = extra.get('provenance') or {}
        settings = row.get('settings') or {}
        key = extra.get('comparison_key') or Get_FallbackComparisonKey(extra, row)
        profile = {'run_id': row.get('run_id'), 'source_path': row.get('source_path'), 'model': row.get('model'),
                   'label': settings.get('label'), 'engine': row.get('engine'), 'hardware': row.get('hardware'), 'settings': settings,
                   'score': row.get('percent'), 'correct': row.get('correct'), 'total': row.get('total'), 'metric': entry['metric'],
                   'provenance': provenance, 'extra': extra, 'is_best': False, 'comparison_key': key}
        entry['profiles'].append(profile)
        groups.setdefault((task_id, key), []).append(profile)

    for (task_id, _), profiles in groups.items():
        if host_id is None or task_id in INFORMATIONAL_TASK_IDS:
            continue
        if len(profiles) < 2:
            continue  # a lone row would be a synthetic winner, so it stays unranked
        best = max((p['score'] for p in profiles if p['score'] is not None), default=None)
        if best is None:
            continue
        for p in profiles:
            p['is_best'] = p['score'] == best

    for entry in entries:
        if host_id is None:
            entry['profiles'].sort(key=lambda p: (p['source_path'] or '', str(p['run_id'])))
        else:
            entry['profiles'].sort(key=lambda p: (p['score'] is None, -(p['score'] or 0.0), p['source_path'] or ''))
        if entry['informational']:
            for p in entry['profiles']:
                p['is_best'] = False
    return entries
