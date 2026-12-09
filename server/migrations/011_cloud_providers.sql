-- Cloud settings contain no credentials. Keys reuse the managed engine-key files.
CREATE TABLE cloud_providers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    kind text NOT NULL CHECK (kind IN ('openai', 'openai-responses', 'anthropic', 'azure-openai')),
    base_url text NOT NULL,
    extra_headers jsonb NOT NULL DEFAULT '{}',
    enabled boolean NOT NULL DEFAULT true,
    request_concurrency integer NOT NULL DEFAULT 1 CHECK (request_concurrency BETWEEN 1 AND 32),
    budget_enabled boolean NOT NULL DEFAULT false,
    job_cap_usd numeric(24, 12) CHECK (job_cap_usd > 0),
    monthly_cap_usd numeric(24, 12) CHECK (monthly_cap_usd > 0),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE cloud_models (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_id uuid NOT NULL REFERENCES cloud_providers(id),
    model text NOT NULL CHECK (length(model) BETWEEN 1 AND 200),
    label text NOT NULL CHECK (length(label) BETWEEN 1 AND 200),
    input_price numeric(24, 12) CHECK (input_price >= 0),
    output_price numeric(24, 12) CHECK (output_price >= 0),
    cached_input_price numeric(24, 12) CHECK (cached_input_price >= 0),
    price_date date,
    UNIQUE(provider_id, model)
);
CREATE TABLE cloud_spend (
    request_id uuid PRIMARY KEY,
    ts timestamptz NOT NULL DEFAULT now(),
    provider_id uuid NOT NULL REFERENCES cloud_providers(id),
    model_id uuid NOT NULL REFERENCES cloud_models(id),
    host_id uuid REFERENCES hosts(id) ON DELETE SET NULL,
    run_id uuid REFERENCES runs(id) ON DELETE SET NULL,
    job_id uuid REFERENCES jobs(id) ON DELETE SET NULL,
    step_index integer NOT NULL DEFAULT 0,
    input_tokens bigint CHECK (input_tokens >= 0),
    output_tokens bigint CHECK (output_tokens >= 0),
    cached_tokens bigint CHECK (cached_tokens >= 0),
    cost_usd numeric(24, 12),
    reserved_usd numeric(24, 12) NOT NULL DEFAULT 0,
    prices jsonb NOT NULL,
    settled boolean NOT NULL DEFAULT false
);
CREATE INDEX cloud_spend_month ON cloud_spend(provider_id, ts);
CREATE INDEX cloud_spend_job ON cloud_spend(job_id);
