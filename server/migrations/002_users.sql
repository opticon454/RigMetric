-- Multi-user accounts: people with roles, browser sessions, personal API tokens and an audit trail.

CREATE TABLE users (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    username             text NOT NULL,
    display_name         text NOT NULL DEFAULT '',
    password_hash        text NOT NULL,
    role                 text NOT NULL DEFAULT 'viewer' CHECK (role IN ('viewer', 'operator', 'admin')),
    disabled             boolean NOT NULL DEFAULT false,
    must_change_password boolean NOT NULL DEFAULT false,
    created_at           timestamptz NOT NULL DEFAULT now(),
    last_login           timestamptz
);
CREATE UNIQUE INDEX users_username ON users (lower(username));

-- A browser session. Only a hash of the cookie value is stored.
CREATE TABLE sessions (
    token_hash text PRIMARY KEY,
    user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    last_used  timestamptz NOT NULL DEFAULT now(),
    ip         text,
    user_agent text
);
CREATE INDEX sessions_user ON sessions (user_id);

-- A personal API token for scripts, AI command lines (MCP) and the API. Only a hash is stored; the token is shown once.
CREATE TABLE api_tokens (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       text NOT NULL,
    token_hash text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz,
    last_used  timestamptz,
    revoked_at timestamptz
);
CREATE INDEX api_tokens_user ON api_tokens (user_id);

CREATE TABLE audit_log (
    id       bigserial PRIMARY KEY,
    ts       timestamptz NOT NULL DEFAULT now(),
    user_id  uuid,
    username text NOT NULL,
    action   text NOT NULL,
    target   text,
    detail   jsonb NOT NULL DEFAULT '{}',
    ip       text
);
CREATE INDEX audit_ts ON audit_log (ts DESC);

-- Who started things. The name is kept as text so history survives a deleted account.
ALTER TABLE plans     ADD COLUMN created_by text;
ALTER TABLE jobs      ADD COLUMN created_by text;
ALTER TABLE schedules ADD COLUMN created_by text;
