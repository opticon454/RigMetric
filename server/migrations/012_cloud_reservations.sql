-- Outstanding requests reserve budget before an agent can make a paid call.
ALTER TABLE cloud_spend ADD COLUMN input_limit bigint;
ALTER TABLE cloud_spend ADD COLUMN output_limit bigint;
ALTER TABLE cloud_spend ADD COLUMN active boolean NOT NULL DEFAULT false;
CREATE INDEX cloud_spend_active ON cloud_spend(provider_id) WHERE active;
