-- The public question sets and the burst speed test were replaced by generated tests and a fixed-length speed test
-- (docs/plan-measurement-accuracy.md). Every result stored before that is kept as a legacy archive and never ranked.
ALTER TABLE runs ADD COLUMN IF NOT EXISTS legacy boolean NOT NULL DEFAULT false;
UPDATE runs SET legacy = true;
CREATE INDEX IF NOT EXISTS runs_ranked ON runs (kind, status) WHERE NOT legacy;
