-- Who created a plan, job or schedule is now a user id, not a name, so a name can change. The old text column stays (the previous release reads it).
-- 00000000-0000-0000-0000-0000000000d1 is the default user, which the application creates at start: it owns everything in the single-user modes.
ALTER TABLE plans     ADD COLUMN created_by_id uuid;
ALTER TABLE jobs      ADD COLUMN created_by_id uuid;
ALTER TABLE schedules ADD COLUMN created_by_id uuid;

UPDATE plans     SET created_by_id = COALESCE((SELECT u.id FROM users u WHERE lower(u.username) = lower(plans.created_by) LIMIT 1),     '00000000-0000-0000-0000-0000000000d1');
UPDATE jobs      SET created_by_id = COALESCE((SELECT u.id FROM users u WHERE lower(u.username) = lower(jobs.created_by) LIMIT 1),      '00000000-0000-0000-0000-0000000000d1');
UPDATE schedules SET created_by_id = COALESCE((SELECT u.id FROM users u WHERE lower(u.username) = lower(schedules.created_by) LIMIT 1), '00000000-0000-0000-0000-0000000000d1');

CREATE INDEX jobs_created_by_id ON jobs (created_by_id);
