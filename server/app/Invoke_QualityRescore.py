"""Preview, apply or reverse a correction to archived quality results."""

import argparse
import json
import math
import re
import sys
import subprocess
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


MARKER_RECORD = 'thinking_marker_rescore'
MARKER_REASON = 'Correct marking after an end-of-thinking marker'
REPLAY_SETS = {'instructions', 'reasoning', 'tools', 'longcontext', 'needle', 'mmlupro', 'ifeval'}
MARK_FIELDS = ('correct', 'unreadable', 'reasoning', 'metrics')


def Get_MarkerSummary(run, samples, changes):
    score = run['score']
    summary = run['summary']
    total = score['total']
    if [s['seq'] for s in samples] != list(range(total)):
        return None
    answered = [s for s in samples if s['ok']]
    if not answered or any(type(s['extra'].get(k)) is not bool for s in answered for k in MARK_FIELDS[:3]):
        return None
    original = {key: sum(s['extra'][key] for s in answered) for key in MARK_FIELDS[:3]}
    if (original['correct'] != score['correct'] or summary.get('answered') != len(answered)
            or any(summary.get(key) != count for key, count in original.items())
            or not math.isclose(score['percent'], 100 * original['correct'] / len(answered), abs_tol=1e-8)):
        return None
    amended = [changes.get(s['seq'], s['extra']) for s in answered]
    values = {key: sum(s[key] for s in amended) for key in MARK_FIELDS[:3]}
    metrics = defaultdict(lambda: [0, 0])
    for answer in amended:
        for key, (passes, attempts) in (answer.get('metrics') or {}).items():
            metrics[key][0] += passes
            metrics[key][1] += attempts
    if metrics:
        values['metrics'] = {key: {'correct': passes, 'total': attempts, 'percent': 100 * passes / attempts}
                             for key, (passes, attempts) in metrics.items() if attempts}
    values['answered'] = len(answered)
    return values


def Read_MarkerSamples(conn, run_id):
    return conn.execute("""
        SELECT id, seq, ok, extra FROM samples WHERE run_id = %s AND phase = 'measured' ORDER BY seq
        """, (run_id,)).fetchall()


def Write_MarkerSample(conn, sample_id, fields):
    conn.execute('UPDATE samples SET extra = (extra - %s::text[]) || %s WHERE id = %s',
                 (list(MARK_FIELDS), Jsonb(fields), sample_id))


def Invoke_MarkerRescore(conn, replay=None, *, apply=False, revert=False, ids=()):
    if apply:
        conn.execute('SELECT pg_advisory_xact_lock(%s)', (727302,))
    rows = conn.execute("""
        SELECT r.id, r.status, r.settings, r.summary, to_jsonb(q) AS score
        FROM runs r LEFT JOIN quality_scores q ON q.run_id = r.id AND q.set_name = r.settings->>'set'
        WHERE r.kind = 'quality' AND (%s OR r.id = ANY(%s::uuid[]))
        ORDER BY r.id
        """ + ('FOR UPDATE OF r' if apply else ''), (not ids, list(ids))).fetchall()
    if ids and len(rows) != len(set(ids)):
        raise ValueError('One or more selected quality runs are missing')
    details = []
    for run in rows:
        score, summary, settings = run['score'], run['summary'], run['settings']
        previous = summary.get(MARKER_RECORD) or {}
        active = previous and not previous.get('reverted')
        detail = {'id': str(run['id']), 'set': settings.get('set'), 'method': summary.get('method_id'),
                  'old_correct': score['correct'] if score else None, 'old_percent': score['percent'] if score else None,
                  'old_answered': summary.get('answered'), 'size': score['total'] if score else settings.get('size'),
                  'old_status': run['status']}
        detail.update(new_correct=detail['old_correct'], new_percent=detail['old_percent'],
                      new_answered=detail['old_answered'], new_status=detail['old_status'])
        if revert:
            if not active:
                continue
            if not score or summary.get('method_id') != previous['method']:
                raise ValueError(f"Run {run['id']} changed after the correction")
            old = previous['score']
            original = previous['summary']
            detail.update(outcome='reverted', new_correct=old['correct'], new_percent=old['percent'],
                          new_answered=original.get('answered'), new_status=previous['status'])
            details.append(detail)
            if apply:
                for sample in previous['samples']:
                    Write_MarkerSample(conn, sample['id'], sample['fields'])
                restored = {k: v for k, v in summary.items() if k not in previous['fields']}
                restored.update({k: v for k, v in original.items() if k in previous['fields']})
                restored[MARKER_RECORD] = {**previous, 'reverted': True}
                conn.execute('UPDATE runs SET status = %s, summary = %s WHERE id = %s',
                             (previous['status'], Jsonb(restored), run['id']))
                conn.execute('UPDATE quality_scores SET correct = %s, percent = %s, extra = %s WHERE run_id = %s AND set_name = %s',
                             (old['correct'], old['percent'], Jsonb(old['extra']), run['id'], old['set_name']))
            continue
        details.append(detail)
        if active or summary.get('thinking_marker_method'):
            detail['outcome'] = 'already_corrected'
            continue
        if settings.get('set') not in REPLAY_SETS:
            detail['outcome'] = 'set_cannot_be_reproduced'
            continue
        if run['status'] != 'complete' or not score or score['percent'] is None or not summary.get('method_id'):
            detail['outcome'] = 'no_complete_result'
            continue
        samples = Read_MarkerSamples(conn, run['id'])
        before = Get_MarkerSummary(run, samples, {})
        if before is None:
            detail['outcome'] = 'inconsistent_evidence'
            continue
        if 'metrics' in before and before['metrics'] != score['extra'].get('metrics'):
            detail['outcome'] = 'inconsistent_evidence'
            continue
        result = replay({'set': settings['set'], 'sample': settings.get('sample') or '', 'size': score['total'],
                         'questions_sha256': score['extra'].get('questions_sha256') or '',
                         'method': summary['method_id'], 'archive': [
                             {'seq': s['seq'], 'ok': s['ok'], 'extra': s['extra']} for s in samples]})
        detail.update(outcome=result['outcome'], clipped=result.get('clipped', []), skipped=result.get('skipped', []))
        if result['outcome'] != 'rescored':
            continue
        changes = {s['seq']: {k: s[k] for k in MARK_FIELDS if k in s} for s in result.get('changes', [])}
        values = Get_MarkerSummary(run, samples, changes)
        correct, answered = values['correct'], values['answered']
        percent = 100 * correct / answered
        status = run['status']
        if summary.get('thinking') == 'off' and values['reasoning'] * 100 > answered * 5:
            status = 'unsupported'
            values['validity'] = {'status': status, 'reasons': [
                f"thinking was not switched off: {values['reasoning']} of {answered} replies reasoned"]}
        method = result['method']
        detail.update(new_correct=correct, new_answered=answered, new_percent=percent, new_status=status,
                      new_method=method, changed_samples=len(changes))
        if not apply:
            continue
        archived = []
        for sample in samples:
            if sample['seq'] in changes:
                archived.append({'id': sample['id'], 'fields': {k: sample['extra'][k] for k in MARK_FIELDS if k in sample['extra']}})
                Write_MarkerSample(conn, sample['id'], changes[sample['seq']])
        changes_to_summary = {**values, 'method_id': method}
        original = {k: summary[k] for k in changes_to_summary if k in summary}
        record = {'reason': MARKER_REASON, 'status': run['status'], 'summary': original, 'score': score,
                  'fields': list(changes_to_summary), 'samples': archived, 'method': method, 'skipped': detail['skipped']}
        revised = {**summary, **changes_to_summary, MARKER_RECORD: record}
        extra = {**score['extra'], **{k: v for k, v in values.items() if k != 'validity'},
                 'method_id': method, 'ci95': Get_Wilson(correct, answered)}
        conn.execute('UPDATE quality_scores SET correct = %s, percent = %s, extra = %s WHERE run_id = %s AND set_name = %s',
                     (correct, percent, Jsonb(extra), run['id'], settings['set']))
        conn.execute('UPDATE runs SET status = %s, summary = %s WHERE id = %s', (status, Jsonb(revised), run['id']))
    return {'applied': apply, 'revert': revert, 'reason': MARKER_REASON,
            'outcomes': dict(Counter(row['outcome'] for row in details)), 'runs': details}


def Run_MarkerRescore(conn, args):
    if args.revert:
        return Invoke_MarkerRescore(conn, apply=args.apply, revert=True, ids=args.run_id)
    command = [args.replayer]
    if args.dataset_cache:
        command.extend(('-dataset-cache', args.dataset_cache))
    if args.ifeval_python:
        command.extend(('-ifeval-python', args.ifeval_python))
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8') as worker:
        def Replay(request):
            worker.stdin.write(json.dumps(request) + '\n')
            worker.stdin.flush()
            answer = worker.stdout.readline()
            if not answer:
                raise RuntimeError('The archive replay process did not return a verdict')
            return json.loads(answer)

        try:
            report = Invoke_MarkerRescore(conn, Replay, apply=args.apply, ids=args.run_id)
        finally:
            worker.stdin.close()
        if worker.wait():
            raise RuntimeError('The archive replay process did not finish successfully')
        return report


def Main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='write the revised scores after backing up PostgreSQL')
    parser.add_argument('--thinking-markers', action='store_true', help='preview marking after end-of-thinking markers')
    parser.add_argument('--revert', action='store_true', help='preview restoring the original scores for this correction')
    parser.add_argument('--run-id', action='append', default=[], help='limit the marker correction or reversal to a quality run')
    parser.add_argument('--replayer', default='Get-QualityReplay', help='path to the Go archive replay executable')
    parser.add_argument('--dataset-cache', help='existing cache with pinned public benchmark questions')
    parser.add_argument('--ifeval-python', help='trusted Python executable with the pinned IFEval scorer available')
    args = parser.parse_args()
    if args.revert and not args.thinking_markers:
        parser.error('--revert requires --thinking-markers')
    if args.run_id and not args.thinking_markers:
        parser.error('--run-id requires --thinking-markers')
    methods = None if args.thinking_markers else json.load(sys.stdin)
    with psycopg.connect(Get_DatabaseUrl(), row_factory=dict_row) as conn:
        if not args.apply:
            conn.execute('SET TRANSACTION READ ONLY')
        report = Run_MarkerRescore(conn, args) if args.thinking_markers else Invoke_QualityRescore(conn, methods, apply=args.apply)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    Main()
