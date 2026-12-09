ALTER TABLE hosts ADD COLUMN reference jsonb, ADD COLUMN reference_state jsonb;
ALTER TABLE runs ADD COLUMN held boolean NOT NULL DEFAULT false;
