ALTER TABLE ai_actions ADD COLUMN IF NOT EXISTS executed_at timestamptz DEFAULT now();
ALTER TABLE ai_actions ADD COLUMN IF NOT EXISTS hourly_count integer DEFAULT 0;

CREATE INDEX IF NOT EXISTS idx_ai_actions_executed ON ai_actions(executed_at) WHERE status = 'done';
