CREATE TABLE ai_actions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid REFERENCES users(id),   -- NULL when authentication is off (anonymous caller)
    tool        text NOT NULL,
    arguments   jsonb NOT NULL DEFAULT '{}',
    summary     text NOT NULL,
    risk        text NOT NULL CHECK (risk IN ('low', 'medium', 'high')),
    status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'failed', 'cancelled', 'expired')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL
);
