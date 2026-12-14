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
