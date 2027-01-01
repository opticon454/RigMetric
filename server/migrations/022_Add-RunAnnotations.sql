ALTER TABLE runs
    ADD COLUMN exclusion_reason text CHECK (btrim(exclusion_reason) <> ''),
    ADD COLUMN note text;
