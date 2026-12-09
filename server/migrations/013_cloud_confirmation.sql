-- Paid jobs and recurring schedules require explicit consent; earlier rows fail closed.
ALTER TABLE jobs ADD COLUMN cloud_confirmed boolean NOT NULL DEFAULT false;
ALTER TABLE schedules ADD COLUMN cloud_confirmed boolean NOT NULL DEFAULT false;
