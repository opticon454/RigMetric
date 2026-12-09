ALTER TABLE plans ADD COLUMN is_template boolean NOT NULL DEFAULT false;
-- Plans never queued or scheduled were saved by hand with "Save plan": keep offering them.
UPDATE plans p SET is_template = true
 WHERE NOT EXISTS (SELECT 1 FROM schedules s WHERE s.plan_id = p.id)
   AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.plan_id = p.id);
