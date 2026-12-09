-- rigmetric schema, version 1.
-- Raw records are kept as jsonb beside normalised columns so nothing is lost and nothing needs a re-import to query.

CREATE TABLE hosts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL UNIQUE,
    token_hash  text,
    os          text,
    arch        text,
    hardware    jsonb NOT NULL DEFAULT '{}',
    profile     jsonb NOT NULL DEFAULT '{}',
    status      text NOT NULL DEFAULT 'offline',
    last_seen   timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE plans (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL,
    steps       jsonb NOT NULL DEFAULT '[]',
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE schedules (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    plan_id     uuid NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
    host_id     uuid NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
    kind        text NOT NULL CHECK (kind IN ('once', 'cron')),
    cron        text,
    tz          text NOT NULL DEFAULT 'Australia/Perth',
    run_at      timestamptz,
    misfire     text NOT NULL DEFAULT 'skip' CHECK (misfire IN ('skip', 'run_late')),
    enabled     boolean NOT NULL DEFAULT true,
    next_run_at timestamptz,
    last_run_at timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX schedules_due ON schedules (next_run_at) WHERE enabled;

CREATE TABLE jobs (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    plan_id     uuid REFERENCES plans(id) ON DELETE SET NULL,
    host_id     uuid NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
    schedule_id uuid REFERENCES schedules(id) ON DELETE SET NULL,
    trigger     text NOT NULL DEFAULT 'manual',
    status      text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued', 'running', 'done', 'failed', 'cancelled', 'skipped', 'missed', 'interrupted')),
    reason      text,
    steps       jsonb NOT NULL DEFAULT '[]',
    progress    jsonb NOT NULL DEFAULT '{}',
    attempts    integer NOT NULL DEFAULT 0,
    queued_at   timestamptz NOT NULL DEFAULT now(),
    started_at  timestamptz,
    finished_at timestamptz
);
CREATE INDEX jobs_host_status ON jobs (host_id, status);

CREATE TABLE runs (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    host_id        uuid REFERENCES hosts(id) ON DELETE SET NULL,
    host_name      text,
    job_id         uuid REFERENCES jobs(id) ON DELETE SET NULL,
    kind           text NOT NULL CHECK (kind IN ('speed', 'quality', 'agent', 'load', 'other')),
    status         text NOT NULL DEFAULT 'running',
    source         text NOT NULL DEFAULT 'live' CHECK (source IN ('live', 'import')),
    source_path    text UNIQUE,
    engine         text,
    engine_version text,
    family         text,
    model          text,
    quantisation   text,
    gpu_mode       text,
    context        integer,
    prompt_tokens  integer,
    tags           text[] NOT NULL DEFAULT '{}',
    started_at     timestamptz,
    finished_at    timestamptz,
    settings       jsonb NOT NULL DEFAULT '{}',
    hardware       jsonb NOT NULL DEFAULT '{}',
    summary        jsonb NOT NULL DEFAULT '{}',
    raw            jsonb,
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX runs_kind ON runs (kind);
CREATE INDEX runs_model ON runs (family, quantisation);
CREATE INDEX runs_finished ON runs (finished_at DESC);
CREATE INDEX runs_tags ON runs USING gin (tags);
CREATE INDEX runs_host ON runs (host_name);

-- One row per request: the raw numbers behind every statistics table.
CREATE TABLE samples (
    id            bigserial PRIMARY KEY,
    run_id        uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    seq           integer NOT NULL,
    phase         text NOT NULL DEFAULT 'measured',
    ok            boolean NOT NULL DEFAULT true,
    error         text,
    prompt_tokens integer,
    output_tokens integer,
    ttft_ms       double precision,
    ttst_ms       double precision,
    itl_ms        double precision,
    latency_ms    double precision,
    prefill_tps   double precision,
    decode_tps    double precision,
    extra         jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX samples_run ON samples (run_id, seq);

CREATE TABLE quality_scores (
    run_id    uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    set_name  text NOT NULL,
    correct   integer NOT NULL,
    total     integer NOT NULL,
    percent   double precision NOT NULL,
    extra     jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (run_id, set_name)
);

-- Files the importer saw but did not turn into a run (plans, progress, sidecar logs, viewer tests); kept so nothing is silently dropped.
CREATE TABLE evidence (
    path        text PRIMARY KEY,
    kind        text NOT NULL,
    size_bytes  bigint,
    imported_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE telemetry (
    ts      timestamptz NOT NULL,
    host_id uuid REFERENCES hosts(id) ON DELETE CASCADE,
    run_id  uuid REFERENCES runs(id) ON DELETE CASCADE,
    device  text NOT NULL,
    metric  text NOT NULL,
    value   double precision
);
CREATE INDEX telemetry_run ON telemetry (run_id, ts);
CREATE INDEX telemetry_host ON telemetry (host_id, ts DESC);

CREATE TABLE outages (
    id         bigserial PRIMARY KEY,
    host_id    uuid NOT NULL REFERENCES hosts(id) ON DELETE CASCADE,
    run_id     uuid REFERENCES runs(id) ON DELETE SET NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    ended_at   timestamptz,
    cycles     integer NOT NULL DEFAULT 0,
    note       text
);
CREATE UNIQUE INDEX outages_open ON outages (host_id) WHERE ended_at IS NULL;

-- Every live change is written here; the trigger wakes every server worker so browsers get it over SSE.
CREATE TABLE events (
    id      bigserial PRIMARY KEY,
    ts      timestamptz NOT NULL DEFAULT now(),
    type    text NOT NULL,
    host_id uuid,
    run_id  uuid,
    payload jsonb NOT NULL DEFAULT '{}'
);

CREATE FUNCTION notify_event() RETURNS trigger AS $$
BEGIN
    PERFORM pg_notify('rigmetric_events', NEW.id::text);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER events_notify AFTER INSERT ON events FOR EACH ROW EXECUTE FUNCTION notify_event();
