-- Several named API tokens for the single-user modes (each can be reset or removed), replacing the single-row table of migration 008.
CREATE TABLE access_tokens (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name       text NOT NULL,
    token_hash text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used  timestamptz,
    revoked_at timestamptz
);
INSERT INTO access_tokens (name, token_hash, created_at, last_used) SELECT 'First token', token_hash, created_at, last_used FROM access_token;
-- access_token (008) is left in place, unused: the previous release still reads it, and a later migration can drop it.

-- Personal tokens in multi-user mode: 'system' acts with the owner's role everywhere, 'user' only on what the owner created (and never on administration).
ALTER TABLE api_tokens ADD COLUMN scope text NOT NULL DEFAULT 'system' CHECK (scope IN ('system', 'user'));

-- Where an action came from (web, api or mcp) and which token it used.
ALTER TABLE audit_log ADD COLUMN channel text, ADD COLUMN token_name text;
