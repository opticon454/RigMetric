-- Links a resume job to the job it continues, so a late result from the original can withdraw a resume that has not started.
ALTER TABLE jobs ADD COLUMN resume_of uuid REFERENCES jobs(id) ON DELETE SET NULL;

-- Older queued resumes recorded their original job in the event log.
UPDATE jobs AS resume
SET resume_of = original.id
FROM events AS queued
JOIN jobs AS original ON original.host_id = queued.host_id AND original.id::text = queued.payload->>'resume_of'
WHERE queued.type = 'job.queued' AND resume.host_id = queued.host_id AND resume.id::text = queued.payload->>'job_id'
  AND resume.trigger = 'resume' AND resume.status = 'queued';

-- Acknowledgements can be lost after commit. Store each receipt in the result's transaction.
CREATE TABLE agent_deliveries (
    host_id uuid NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
    id text NOT NULL,
    PRIMARY KEY (host_id, id)
);
