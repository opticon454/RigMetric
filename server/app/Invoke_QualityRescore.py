"""Recalculate v1.1 generated-set scores from stored reply outcomes."""

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import Get_DatabaseUrl

REPLY_REJECTION = re.compile(r'\d+ of \d+ (?:replies were cut off by the token limit|answers could not be read)')


def Get_Wilson(correct, answered):
    if not answered:
        return [0, 0]
    p, z = correct / answered, 1.96
    centre = (p + z * z / (2 * answered)) / (1 + z * z / answered)
    spread = z * math.sqrt(p * (1 - p) / answered + z * z / (4 * answered * answered)) / (1 + z * z / answered)
    return [math.floor(value * 1000 + 0.5) / 10 for value in (centre - spread, centre + spread)]


def Get_RevisedQuality(run, samples):
    summary = run['summary']
    validity = summary['validity']
    reasons = validity.get('reasons') or []
    reply_rejection = (run['status'] == validity['status'] == 'invalid' and reasons
                       and all(REPLY_REJECTION.fullmatch(reason) for reason in reasons))
    countable = run['status'] == 'complete' or reply_rejection
    score = run['score']
    if score is None:
        return ('missing_replies', None) if countable else ('measurement_failure', None)
    total = score['total']
    if [sample['seq'] for sample in samples] != list(range(total)):
        return ('missing_replies', None) if countable else ('measurement_failure', None)

    answered = [sample for sample in samples if sample['ok']]
    if any(not sample['has_reply'] or type(sample['correct']) is not bool
           or type(sample['unreadable']) is not bool or type(sample['reasoning']) is not bool
           or not isinstance(sample['finish'], str) for sample in answered):
        return ('missing_replies', None) if countable else ('measurement_failure', None)

    errors = total - len(answered)
    reasoning = sum(sample['reasoning'] for sample in answered)
    unreadable = sum(sample['unreadable'] for sample in answered)
    truncated = sum(sample['finish'] == 'length' for sample in samples)
    correct = sum(sample['correct'] for sample in answered)
    evidence = {'total': total, 'answered': len(answered), 'errors': errors, 'reasoning': reasoning,
                'unreadable': unreadable, 'truncated': truncated, 'correct': correct}
    if score['correct'] != correct or any(summary.get(key) != value for key, value in evidence.items()):
        return ('inconsistent_evidence', None) if countable else ('measurement_failure', None)

    changed = [sample['seq'] for sample in answered if sample['correct']
               and (sample['unreadable'] or sample['finish'] == 'length')]
    evidence['correct'] -= len(changed)
    status = run['status']
    if status == 'complete' and not answered:
        status = 'invalid'
        validity = {'status': status, 'reasons': ['no questions were answered']}
    elif reply_rejection and answered and errors * 100 <= total * 2 and (
            summary['thinking'] == 'on' or reasoning * 100 <= len(answered) * 5):
        status = 'complete'
        validity = {'status': status, 'reasons': []}

    return ('rescored' if status == 'complete' else 'measurement_failure',
            (status, validity, evidence, changed))


def Invoke_QualityRescore(conn, methods, apply=False):
    by_id = {}
    for method in methods:
        for old in method['previous']:
            if old in by_id or old == method['current']:
                raise ValueError(f'Duplicate or unchanged historical method {old}')
            by_id[old] = method
    if not by_id:
        raise ValueError('No historical methods supplied')
    if apply:
        conn.execute('SELECT pg_advisory_xact_lock(%s)', (727302,))
    runs = conn.execute("""
        SELECT r.id, r.host_name, r.job_id, r.model, r.settings, r.summary, r.status, to_jsonb(q) AS score
        FROM runs r
        LEFT JOIN quality_scores q ON q.run_id = r.id AND q.set_name = r.settings->>'set'
        WHERE r.kind = 'quality' AND NOT r.legacy AND r.status <> 'running'
          AND r.summary->>'method_id' = ANY(%s)
        ORDER BY r.id
        """ + ('FOR UPDATE OF r' if apply else ''), (list(by_id),)).fetchall()
    samples = defaultdict(list)
    scored_ids = [row['id'] for row in runs if row['score'] is not None]
    for sample in conn.execute("""
        SELECT run_id, seq, ok, extra->'correct' AS correct, extra->'reasoning' AS reasoning,
               extra->'unreadable' AS unreadable, extra->>'finish_reason' AS finish,
               jsonb_typeof(extra->'response') = 'string' AS has_reply
        FROM samples WHERE run_id = ANY(%s) AND phase = 'measured' ORDER BY run_id, seq
        """, (scored_ids,)):
        samples[sample['run_id']].append(sample)

    totals = defaultdict(Counter)
    details = []
    for run in runs:
        settings, summary, score = run['settings'], run['summary'], run['score']
        old = summary['method_id']
        method = by_id[old]
        identity = (settings.get('set'), settings.get('size'), summary.get('thinking'), settings.get('template_sha256'))
        expected = (method['set'], method['size'], method['thinking'], method['template_sha256'])
        if identity != expected or (score is not None and (
                score['extra'].get('questions_sha256') != method['questions_sha256']
                or score['extra'].get('template_sha256') != method['template_sha256'])):
            outcome, revised = 'method_mismatch', None
        else:
            outcome, revised = Get_RevisedQuality(run, samples[run['id']])
        host = run['host_name']
        totals[host][outcome] += 1
        details.append({'id': str(run['id']), 'host': host, 'job_id': str(run['job_id']) if run['job_id'] else None,
                        'model': run['model'], 'set': settings['set'], 'size': settings['size'],
                        'thinking': summary['thinking'], 'previous_method': old, 'previous_status': run['status'],
                        'method': method['current'], 'outcome': outcome})
        if outcome not in ('rescored', 'measurement_failure'):
            continue
        # Keep the original summary and score on the original run, including its validity and interval.
        updated = {**summary, 'method_id': method['current'],
                   'quality_rescore': {'summary': summary, 'status': run['status'], 'score': score}}
        status = run['status']
        if revised is not None:
            status, validity, evidence, changed = revised
            updated.update(evidence, validity=validity)
            details[-1].update(status=status, correct=evidence['correct'], answered=evidence['answered'],
                               unreadable=evidence['unreadable'], truncated=evidence['truncated'])
            if apply:
                answered, correct = evidence['answered'], evidence['correct']
                extra = {**score['extra'], **evidence, 'method_id': method['current'], 'ci95': Get_Wilson(correct, answered)}
                conn.execute('UPDATE quality_scores SET correct = %s, percent = %s, extra = %s WHERE run_id = %s AND set_name = %s',
                             (correct, 100 * correct / answered if answered else 0, Jsonb(extra), run['id'], settings['set']))
                if changed:
                    conn.execute("""
                        UPDATE samples SET extra = extra || '{"original_correct":true,"correct":false}'::jsonb
                        WHERE run_id = %s AND phase = 'measured' AND seq = ANY(%s)
                        """, (run['id'], changed))
        elif score is not None:
            # Partial or inconsistent evidence cannot yield a revised score, even when the failure is already known.
            continue
        if apply:
            conn.execute('UPDATE runs SET status = %s, summary = %s WHERE id = %s', (status, Jsonb(updated), run['id']))
    return {'applied': apply, 'hosts': {host: dict(counts) for host, counts in totals.items()}, 'runs': details}


def Main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='write the revised scores after backing up PostgreSQL')
    args = parser.parse_args()
    methods = json.load(sys.stdin)
    with psycopg.connect(Get_DatabaseUrl(), row_factory=dict_row) as conn:
        if not args.apply:
            conn.execute('SET TRANSACTION READ ONLY')
        report = Invoke_QualityRescore(conn, methods, apply=args.apply)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    Main()
