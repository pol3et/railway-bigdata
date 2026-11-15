SET LOCAL ROLE data_owner;
CREATE TABLE ops.processor (
    processor_key text PRIMARY KEY CHECK (processor_key ~ '^[a-z][a-z0-9_.]*@[1-9][0-9]*$'),
    owner_role text NOT NULL,
    lane text NOT NULL CHECK (lane IN ('net','cpu','doc','embed','model')),
    queue_key text NOT NULL CHECK (btrim(queue_key)<>''),
    priority_class text NOT NULL CHECK (priority_class IN ('interactive','admin','scheduled','eval','learning','backfill')),
    max_attempts integer NOT NULL CHECK (max_attempts>0),
    retryable_errors text[] NOT NULL DEFAULT '{}',
    backoff jsonb NOT NULL CHECK (jsonb_typeof(backoff)='object'),
    timeout_s integer NOT NULL CHECK (timeout_s>0),
    heartbeat_s integer NOT NULL CHECK (heartbeat_s>0 AND heartbeat_s<timeout_s),
    idempotency_template text NOT NULL,
    payload_schema jsonb NOT NULL CHECK (jsonb_typeof(payload_schema)='object'),
    result_schema jsonb NOT NULL CHECK (jsonb_typeof(result_schema)='object'),
    cost_class text NOT NULL CHECK (cost_class IN ('none','model')),
    model_role_label text,
    concurrency_cap integer NOT NULL CHECK (concurrency_cap>0),
    network text NOT NULL CHECK (network IN ('none','egress')),
    event_fields jsonb NOT NULL CHECK (jsonb_typeof(event_fields)='object'),
    continuations jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(continuations)='array'),
    handler text NOT NULL,
    test_ref text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (cost_class<>'model' OR model_role_label IS NOT NULL)
);
CREATE TABLE ops.flow (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    flow_key text NOT NULL UNIQUE,
    title text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('ingest','process','learn','evaluate')),
    owner_role text NOT NULL,
    description text,
    enabled boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE ops.job (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    flow_id uuid NOT NULL REFERENCES ops.flow(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    job_key text NOT NULL,
    processor_key text NOT NULL REFERENCES ops.processor(processor_key) ON DELETE RESTRICT ON UPDATE RESTRICT,
    params jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(params)='object'),
    schedule text,
    timezone text NOT NULL DEFAULT 'UTC',
    enabled boolean NOT NULL DEFAULT true,
    last_planned_window timestamptz,
    next_due_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (flow_id,job_key),
    UNIQUE (id,processor_key)
);
CREATE TABLE ops.host_budget (
    host_key text PRIMARY KEY,
    rate_per_min numeric NOT NULL CHECK (rate_per_min>0 AND rate_per_min<'Infinity'::numeric),
    burst numeric NOT NULL CHECK (burst>0 AND burst<'Infinity'::numeric),
    max_concurrent integer NOT NULL CHECK (max_concurrent>0),
    tokens numeric NOT NULL CHECK (tokens>=0 AND tokens<=burst),
    refilled_at timestamptz NOT NULL DEFAULT now(),
    running integer NOT NULL DEFAULT 0 CHECK (running>=0 AND running<=max_concurrent),
    paused_until timestamptz,
    pause_reason text,
    consecutive_failures integer NOT NULL DEFAULT 0 CHECK (consecutive_failures>=0),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE ops.rate_card (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    provider_profile text NOT NULL,
    model_id text NOT NULL,
    version text NOT NULL,
    input_micro_usd_per_million bigint NOT NULL CHECK (input_micro_usd_per_million>=0),
    cached_micro_usd_per_million bigint NOT NULL CHECK (cached_micro_usd_per_million>=0),
    cache_write_micro_usd_per_million bigint NOT NULL CHECK (cache_write_micro_usd_per_million>=0),
    output_micro_usd_per_million bigint NOT NULL CHECK (output_micro_usd_per_million>=0),
    source_note text NOT NULL,
    valid_from timestamptz NOT NULL,
    UNIQUE (provider_profile,model_id,version)
);
CREATE TABLE ops.run (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    job_id uuid,
    processor_key text NOT NULL REFERENCES ops.processor(processor_key) ON DELETE RESTRICT ON UPDATE RESTRICT,
    root_run_id uuid,
    parent_run_id uuid,
    retry_of_run_id uuid,
    attempt integer NOT NULL DEFAULT 1 CHECK (attempt>0),
    final boolean NOT NULL DEFAULT false,
    workspace_id uuid NOT NULL REFERENCES app.workspace(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    trigger text NOT NULL CHECK (trigger IN ('scheduled','backfill','on_request','manual','retry','continuation')),
    requested_by_kind text NOT NULL CHECK (requested_by_kind IN ('planner','admin','user','agent','system')),
    requested_by_user_id uuid REFERENCES app.user_account(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    -- Composite keys into conv are installed by lane DC's 0016.
    conversation_id uuid,
    agent_run_id uuid,
    turn_id uuid,
    request_id uuid NOT NULL DEFAULT uuidv7(),
    lane text NOT NULL CHECK (lane IN ('net','cpu','doc','embed','model')),
    queue_key text NOT NULL CHECK (btrim(queue_key)<>''),
    host_key text REFERENCES ops.host_budget(host_key) ON DELETE RESTRICT ON UPDATE RESTRICT,
    priority integer NOT NULL CHECK (priority BETWEEN 0 AND 100),
    idempotency_key text NOT NULL CHECK (btrim(idempotency_key)<>''),
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload)='object'),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','held','running','succeeded','failed','cancelled')),
    hold_reason text CHECK (hold_reason IN ('budget','host_paused','circuit_open','approval')),
    cancel_requested boolean NOT NULL DEFAULT false,
    run_after timestamptz NOT NULL DEFAULT now(),
    lease_owner text,
    lease_expires_at timestamptz,
    heartbeat_at timestamptz,
    max_attempts integer NOT NULL CHECK (max_attempts>0 AND attempt<=max_attempts),
    checkpoint jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(checkpoint)='object'),
    result jsonb CHECK (jsonb_typeof(result)='object'),
    counters jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(counters)='object'),
    error_code text,
    error_detail text,
    cost_estimate_micro_usd bigint NOT NULL DEFAULT 0 CHECK (cost_estimate_micro_usd>=0),
    code_ref text,
    log_artifact_sha text CHECK (log_artifact_sha ~ '^[0-9a-f]{64}$'),
    queued_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    UNIQUE (workspace_id,id),
    FOREIGN KEY (job_id,processor_key) REFERENCES ops.job(id,processor_key) ON DELETE RESTRICT ON UPDATE RESTRICT,
    FOREIGN KEY (workspace_id,root_run_id) REFERENCES ops.run(workspace_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    FOREIGN KEY (workspace_id,parent_run_id) REFERENCES ops.run(workspace_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    FOREIGN KEY (workspace_id,retry_of_run_id) REFERENCES ops.run(workspace_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CHECK (parent_run_id IS NULL OR parent_run_id<>id),
    CHECK (retry_of_run_id IS NULL OR retry_of_run_id<>id),
    CHECK (finished_at IS NULL OR started_at IS NULL OR finished_at>=started_at)
);
CREATE UNIQUE INDEX run_active_idempotency ON ops.run(idempotency_key)
    WHERE status IN ('queued','held','running','succeeded');
CREATE INDEX run_claim ON ops.run(lane,queue_key,priority DESC,run_after) WHERE status IN ('queued','held');
CREATE INDEX run_root ON ops.run(workspace_id,root_run_id);

CREATE TABLE ops.run_event (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL,
    root_run_id uuid,
    workspace_id uuid NOT NULL REFERENCES app.workspace(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    conversation_id uuid,
    turn_id uuid,
    kind text NOT NULL CHECK (kind IN ('queued','started','progress','held','retry_scheduled','succeeded','failed','cancelled')),
    at timestamptz NOT NULL DEFAULT now(),
    data jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(data)='object'),
    FOREIGN KEY (workspace_id,run_id) REFERENCES ops.run(workspace_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    FOREIGN KEY (workspace_id,root_run_id) REFERENCES ops.run(workspace_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT
);
CREATE INDEX run_event_replay ON ops.run_event(workspace_id,run_id,seq);

CREATE TABLE ops.model_call (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL REFERENCES app.workspace(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    role_label text NOT NULL,
    model_profile text NOT NULL,
    provider text NOT NULL,
    model_id text NOT NULL,
    model_revision text,
    prompt_version text NOT NULL,
    prefix_hash text CHECK (prefix_hash ~ '^[0-9a-f]{64}$'),
    input_digest text NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
    input_tokens bigint CHECK (input_tokens>=0),
    cached_tokens bigint CHECK (cached_tokens>=0),
    cache_write_tokens bigint CHECK (cache_write_tokens>=0),
    output_tokens bigint CHECK (output_tokens>=0),
    reasoning_tokens bigint CHECK (reasoning_tokens>=0),
    usage_known boolean NOT NULL DEFAULT false,
    ttft_ms integer CHECK (ttft_ms>=0),
    latency_ms integer CHECK (latency_ms>=0),
    status text NOT NULL CHECK (status IN ('ok','error','refused','timeout','rejected')),
    retry_reason text,
    attempt_no integer NOT NULL DEFAULT 1 CHECK (attempt_no>0),
    provider_request_id text,
    response_artifact_sha text CHECK (response_artifact_sha ~ '^[0-9a-f]{64}$'),
    capability_record_sha text CHECK (capability_record_sha ~ '^[0-9a-f]{64}$'),
    role_setting_version text NOT NULL,
    agent_run_id uuid,
    tool_call_id uuid,
    run_id uuid,
    reading_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id,id),
    FOREIGN KEY (workspace_id,run_id) REFERENCES ops.run(workspace_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CHECK (num_nonnulls(agent_run_id,run_id)=1),
    CHECK (tool_call_id IS NULL OR agent_run_id IS NOT NULL),
    CHECK (reading_id IS NULL OR run_id IS NOT NULL),
    CHECK (usage_known OR num_nonnulls(input_tokens,cached_tokens,cache_write_tokens,output_tokens,reasoning_tokens)=0)
);
CREATE INDEX model_call_cache ON ops.model_call(role_label,prompt_version,model_id,input_digest) WHERE status='ok';
CREATE TABLE ops.spend_entry (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL REFERENCES app.workspace(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    kind text NOT NULL CHECK (kind IN ('reservation','settlement','release','adjustment')),
    allowance text NOT NULL CHECK (allowance IN ('interactive','pipeline','evaluation')),
    role_label text NOT NULL,
    -- Signed integer micro-dollars: releases/reversals can be negative.
    amount_micro_usd bigint NOT NULL,
    rate_card_id uuid REFERENCES ops.rate_card(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    model_call_id uuid,
    agent_run_id uuid,
    run_id uuid,
    reverses_entry_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id,id),
    FOREIGN KEY (workspace_id,model_call_id) REFERENCES ops.model_call(workspace_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    FOREIGN KEY (workspace_id,run_id) REFERENCES ops.run(workspace_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    FOREIGN KEY (workspace_id,reverses_entry_id) REFERENCES ops.spend_entry(workspace_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CHECK (reverses_entry_id IS NULL OR reverses_entry_id<>id),
    CHECK (num_nonnulls(agent_run_id,run_id)<=1)
);
CREATE INDEX spend_allowance ON ops.spend_entry(allowance,created_at);
CREATE TABLE ops.admin_action (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL REFERENCES app.workspace(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    actor_user_id uuid REFERENCES app.user_account(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    -- Actions are extensible: lane R adds storage actions without rewriting DDL.
    action text NOT NULL CHECK (btrim(action)<>''),
    target_kind text NOT NULL,
    target_id text NOT NULL,
    request_id uuid NOT NULL,
    params jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(params)='object'),
    reason text,
    result jsonb NOT NULL CHECK (jsonb_typeof(result)='object'),
    at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id,request_id)
);

-- Guard the immutable attribution/definition columns even for table owners.
-- Column-level runtime grants and logged admin exceptions are lane S's 0019.
CREATE FUNCTION ops.guard_job_update() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE allowed text[];
BEGIN
    allowed := CASE TG_TABLE_NAME
        WHEN 'run' THEN ARRAY['status','final','hold_reason','cancel_requested','run_after','lease_owner',
            'lease_expires_at','heartbeat_at','checkpoint','result','counters','error_code','error_detail',
            'cost_estimate_micro_usd','log_artifact_sha','started_at','finished_at']
        WHEN 'job' THEN ARRAY['last_planned_window','next_due_at']
        WHEN 'host_budget' THEN ARRAY['tokens','refilled_at','running','paused_until','pause_reason',
            'consecutive_failures','updated_at']
    END;
    IF allowed IS NULL OR to_jsonb(NEW)-allowed IS DISTINCT FROM to_jsonb(OLD)-allowed THEN
        RAISE EXCEPTION 'Immutable columns changed on ops.%',TG_TABLE_NAME USING ERRCODE='55000';
    END IF;
    RETURN NEW;
END $$;
DO $$ DECLARE name text; BEGIN
    FOREACH name IN ARRAY ARRAY['processor','flow','rate_card','run_event','model_call','spend_entry','admin_action'] LOOP
        EXECUTE format('CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON ops.%I
            FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()',name);
    END LOOP;
    FOREACH name IN ARRAY ARRAY['job','host_budget','run'] LOOP
        EXECUTE format('CREATE TRIGGER reject_removal BEFORE DELETE OR TRUNCATE ON ops.%I
            FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()',name);
        EXECUTE format('CREATE TRIGGER guard_update BEFORE UPDATE ON ops.%I
            FOR EACH ROW EXECUTE FUNCTION ops.guard_job_update()',name);
    END LOOP;
END $$;
RESET ROLE;
