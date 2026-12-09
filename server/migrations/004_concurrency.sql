-- Results measured while other models ran on the same machine are not comparable with solo runs.
-- The agent records settings.concurrency = {group_id, models, peers:[{engine, model}]}; these columns make it filterable.
ALTER TABLE runs ADD COLUMN concurrent_models bigint GENERATED ALWAYS AS (
    CASE WHEN settings->'concurrency'->>'models' ~ '^[0-9]+$' THEN GREATEST((settings->'concurrency'->>'models')::bigint, 1) ELSE 1 END) STORED;
ALTER TABLE runs ADD COLUMN concurrent_group text GENERATED ALWAYS AS (settings->'concurrency'->>'group_id') STORED;
CREATE INDEX runs_concurrent ON runs (concurrent_models);
