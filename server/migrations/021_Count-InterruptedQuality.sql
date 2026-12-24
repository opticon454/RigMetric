ALTER TABLE quality_scores ALTER COLUMN percent DROP NOT NULL;

WITH progress AS (
    SELECT r.id, count(s.id) AS total, count(s.id) FILTER (WHERE s.ok) AS answered
    FROM runs r LEFT JOIN samples s ON s.run_id = r.id AND s.phase = 'measured'
    WHERE r.source = 'live' AND r.kind = 'quality' AND r.status IN ('interrupted', 'cancelled')
      AND r.summary ? 'total' AND NOT (r.summary ? 'requested_total')
    GROUP BY r.id
)
UPDATE runs r SET summary = (r.summary - 'metrics') || jsonb_build_object(
    'requested_total', r.summary->'total', 'total', p.total, 'answered', p.answered)
FROM progress p WHERE p.id = r.id;

UPDATE quality_scores q SET percent = NULL, total = (r.summary->>'total')::integer,
    extra = (q.extra - 'metrics' - 'ci95') || jsonb_build_object(
        'requested_total', r.summary->'requested_total', 'total', r.summary->'total', 'answered', r.summary->'answered')
FROM runs r WHERE r.id = q.run_id AND r.source = 'live' AND r.kind = 'quality'
    AND r.status IN ('interrupted', 'cancelled') AND r.summary ? 'requested_total';
