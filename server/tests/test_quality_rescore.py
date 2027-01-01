import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.Invoke_QualityRescore import Invoke_QualityRescore
from app.compare import Get_Answers


async def test_rescore_updates_comparisons_and_preserves_records(database_url):
    method = {'set': 'reasoning', 'size': 3, 'thinking': 'off', 'template_sha256': 'template',
              'questions_sha256': 'questions', 'previous': ['old'], 'current': 'new'}
    settings = {'set': 'reasoning', 'size': 3, 'template_sha256': 'template'}
    counts = {'method_id': 'old', 'thinking': 'off', 'answered': 3, 'total': 3, 'correct': 2,
              'truncated': 1, 'unreadable': 1, 'errors': 0, 'reasoning': 0}
    extra = {**counts, 'questions_sha256': 'questions', 'template_sha256': 'template', 'ci95': [20.8, 93.9]}
    replies = [
        {'response': 'Answer: 4', 'correct': True, 'finish_reason': 'stop', 'unreadable': False, 'reasoning': False},
        {'response': 'Answer: 4', 'correct': True, 'finish_reason': 'length', 'unreadable': False, 'reasoning': False},
        {'response': '', 'correct': False, 'finish_reason': 'stop', 'unreadable': True, 'reasoning': False},
    ]

    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        def Add_Run(summary, samples, score=True):
            run = conn.execute("""
                INSERT INTO runs (kind, status, host_name, settings, summary)
                VALUES ('quality', %s, 'rescore fixture', %s, %s) RETURNING id
                """, (summary['validity']['status'], Jsonb(settings), Jsonb(summary))).fetchone()['id']
            if score:
                conn.execute("INSERT INTO quality_scores VALUES (%s, 'reasoning', 2, 3, %s, %s)",
                             (run, 100 * 2 / 3, Jsonb(extra)))
            for seq, sample in enumerate(samples):
                conn.execute('INSERT INTO samples (run_id, seq, extra) VALUES (%s, %s, %s)', (run, seq, Jsonb(sample)))
            return run

        old = {**counts, 'validity': {'status': 'invalid', 'reasons': ['1 of 3 replies were cut off by the token limit']}}
        run = Add_Run(old, replies)
        missing = Add_Run(old, replies[:1])
        rejected = Add_Run({**counts, 'total': 0, 'validity': {'status': 'invalid',
                            'reasons': ['the template check failed']}}, [], score=False)
        assert Invoke_QualityRescore(conn, [method])['hosts']['rescore fixture'] == {
            'rescored': 1, 'missing_replies': 1, 'measurement_failure': 1}
        assert conn.execute('SELECT status FROM runs WHERE id = %s', (run,)).fetchone()['status'] == 'invalid'
        Invoke_QualityRescore(conn, [method], apply=True)
        row = conn.execute('SELECT status, summary FROM runs WHERE id = %s', (run,)).fetchone()
        assert row['status'] == 'complete'
        summary = row['summary']
        assert (summary['method_id'], summary['correct'], summary['unreadable']) == ('new', 1, 1)
        assert summary['quality_rescore']['summary'] == old
        assert summary['quality_rescore']['score']['extra'] == extra
        stored = conn.execute('SELECT correct, percent, extra FROM quality_scores WHERE run_id = %s', (run,)).fetchone()
        assert stored['correct'] == 1
        assert stored['percent'] == 100 / 3
        assert stored['extra']['ci95'] == [6.1, 79.2]
        grade = conn.execute('SELECT extra FROM samples WHERE run_id = %s AND seq = 1', (run,)).fetchone()['extra']
        assert grade == {**replies[1], 'original_correct': True, 'correct': False}
        assert conn.execute('SELECT summary FROM runs WHERE id = %s', (missing,)).fetchone()['summary'] == old
        failure = conn.execute('SELECT status, summary FROM runs WHERE id = %s', (rejected,)).fetchone()
        assert failure['status'] == 'invalid'
        assert failure['summary']['validity']['reasons'] == ['the template check failed']
        assert Invoke_QualityRescore(conn, [method], apply=True)['hosts']['rescore fixture'] == {'missing_replies': 1}
        async with await psycopg.AsyncConnection.connect(database_url, row_factory=dict_row) as reader:
            conn.commit()
            assert await Get_Answers(reader, run) == {0: True, 1: False, 2: False}
        conn.execute('DELETE FROM runs WHERE id = ANY(%s)', ([run, missing, rejected],))


def test_marker_rescore_preview_apply_and_revert(database_url):
    from app.Invoke_QualityRescore import Invoke_MarkerRescore

    calls = []

    def Replay(request):
        calls.append(request['set'])
        return {'outcome': 'rescored', 'method': 'corrected', 'clipped': [2], 'skipped': [2], 'changes': [
            {'seq': 0, 'correct': True, 'unreadable': False, 'reasoning': False},
            {'seq': 1, 'correct': False, 'unreadable': True, 'reasoning': True},
        ]}

    original = {'method_id': 'before', 'thinking': 'off', 'answered': 3, 'correct': 0, 'unreadable': 3, 'reasoning': 0,
                'validity': {'status': 'complete'}}
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        ids = []
        for test in ('needle', 'coding', 'gpqa'):
            row = conn.execute("""INSERT INTO runs (kind, status, settings, summary)
                VALUES ('quality', 'complete', %s, %s) RETURNING id""",
                (Jsonb({'set': test}), Jsonb(original))).fetchone()
            ids.append(str(row['id']))
            conn.execute('INSERT INTO quality_scores VALUES (%s, %s, 0, 3, 0, %s)',
                         (row['id'], test, Jsonb({'questions_sha256': 'pinned'})))
            for seq, response in enumerate(('</think>7086106', 'Reasoning</think>', '</think>' + 'a' * 1492)):
                conn.execute("INSERT INTO samples (run_id, seq, phase, ok, extra) VALUES (%s, %s, 'measured', true, %s)",
                             (row['id'], seq, Jsonb({'response': response, 'finish_reason': 'stop',
                                                    'correct': False, 'unreadable': True, 'reasoning': False})))

        def Read():
            return conn.execute('SELECT status, summary FROM runs WHERE id = %s', (ids[0],)).fetchone()

        preview = Invoke_MarkerRescore(conn, Replay, ids=ids)
        assert preview['outcomes'] == {'rescored': 1, 'set_cannot_be_reproduced': 2}
        rescue = next(r for r in preview['runs'] if r['set'] == 'needle')
        assert (rescue['old_correct'], rescue['new_correct'], rescue['new_status'], rescue['skipped']) == (0, 1, 'unsupported', [2])
        assert calls == ['needle']
        assert Read() == {'status': 'complete', 'summary': original}

        Invoke_MarkerRescore(conn, Replay, apply=True, ids=ids)
        corrected = Read()
        assert corrected['status'] == 'unsupported'
        assert corrected['summary']['method_id'] == 'corrected'
        provenance = corrected['summary']['thinking_marker_rescore']
        assert provenance['score']['correct'] == 0 and provenance['reason']
        assert Invoke_MarkerRescore(conn, Replay, ids=ids)['outcomes']['already_corrected'] == 1
        assert Invoke_MarkerRescore(conn, revert=True, ids=ids)['runs'][0]['new_correct'] == 0
        assert Read() == corrected

        Invoke_MarkerRescore(conn, revert=True, apply=True, ids=ids)
        restored = Read()
        assert restored['status'] == 'complete'
        assert {k: restored['summary'][k] for k in original} == original
        assert restored['summary']['thinking_marker_rescore']['reverted']
        scores = conn.execute('SELECT correct, percent FROM quality_scores WHERE run_id = %s', (ids[0],)).fetchone()
        assert scores == {'correct': 0, 'percent': 0}
        assert conn.execute("SELECT count(*) AS n FROM samples WHERE run_id = %s AND extra->>'correct' = 'true'",
                            (ids[0],)).fetchone()['n'] == 0
        conn.execute('DELETE FROM runs WHERE id = ANY(%s::uuid[])', (ids,))
