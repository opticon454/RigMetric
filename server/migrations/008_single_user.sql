-- Single-user modes (RIGMETRIC_MULTI_USER off): one API token and the sessions of the shared access password. Nothing in the account tables is touched.
CREATE TABLE access_token (
    id         integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),   -- one row: a new token replaces the old one
    token_hash text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used  timestamptz
);

CREATE TABLE access_sessions (
    token_hash text PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    last_used  timestamptz NOT NULL DEFAULT now(),
    ip         text,
    user_agent text
);
