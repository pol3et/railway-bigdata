-- DC: M 3.11. Application writers and logged administrative exceptions belong to S.
CREATE TABLE conv.conversation (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL REFERENCES app.workspace(id) ON DELETE RESTRICT,
    created_by uuid NOT NULL REFERENCES app.user_account(id) ON DELETE RESTRICT,
    title text NOT NULL,
    report_id uuid,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived','trashed')),
    trashed_by uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    trashed_at timestamptz,
    UNIQUE (workspace_id, id)
);

CREATE TABLE conv.message (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    seq integer NOT NULL CHECK (seq > 0),
    role text NOT NULL CHECK (role IN ('user','assistant','notice')),
    author_user_id uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    agent_run_id uuid,
    parts jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(parts) = 'array'),
    selection jsonb CHECK (jsonb_typeof(selection) = 'object'),
    answer_to text,
    client_request_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, conversation_id, id),
    UNIQUE (workspace_id, conversation_id, seq),
    UNIQUE (workspace_id, conversation_id, client_request_id),
    FOREIGN KEY (workspace_id, conversation_id) REFERENCES conv.conversation(workspace_id, id) ON DELETE RESTRICT
);

CREATE TABLE conv.agent_run (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    task_id uuid NOT NULL,
    parent_run_id uuid,
    trigger_message_id uuid NOT NULL,
    client_request_id text NOT NULL,
    status text NOT NULL CHECK (status IN
        ('running','completed','partial','needs_input','awaiting_approval','refused','failed','cancelled')),
    terminal_reason text,
    model_profile text NOT NULL,
    prompt_profile text NOT NULL CHECK (prompt_profile IN ('evidence','edit')),
    budget_profile text NOT NULL CHECK (budget_profile IN ('quick','standard','audit')),
    route_plans jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(route_plans) = 'array'),
    task_state_after jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(task_state_after) = 'object'),
    prefix_hash text,
    prompt_manifest_version text NOT NULL,
    runtime_version text NOT NULL,
    totals jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(totals) = 'object'),
    trace_artifact_sha text REFERENCES raw.artifact(sha256) ON DELETE RESTRICT,
    final_message_id uuid,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    CHECK (finished_at IS NULL OR finished_at >= started_at),
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, conversation_id, id),
    UNIQUE (workspace_id, id, task_id),
    UNIQUE (workspace_id, conversation_id, client_request_id),
    FOREIGN KEY (workspace_id, conversation_id) REFERENCES conv.conversation(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, conversation_id, parent_run_id)
        REFERENCES conv.agent_run(workspace_id, conversation_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, conversation_id, trigger_message_id)
        REFERENCES conv.message(workspace_id, conversation_id, id) ON DELETE RESTRICT DEFERRABLE INITIALLY IMMEDIATE,
    FOREIGN KEY (workspace_id, conversation_id, final_message_id)
        REFERENCES conv.message(workspace_id, conversation_id, id) ON DELETE RESTRICT DEFERRABLE INITIALLY IMMEDIATE
);
ALTER TABLE conv.message ADD CONSTRAINT message_agent_run_fk
    FOREIGN KEY (workspace_id, conversation_id, agent_run_id)
    REFERENCES conv.agent_run(workspace_id, conversation_id, id) ON DELETE RESTRICT DEFERRABLE INITIALLY IMMEDIATE;

CREATE TABLE conv.tool_call (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    agent_run_id uuid NOT NULL,
    seq integer NOT NULL CHECK (seq > 0),
    attempt_no integer NOT NULL CHECK (attempt_no > 0),
    mcp_server text NOT NULL CHECK (mcp_server IN ('rail-evidence','rail-workspace','harness')),
    tool_name text NOT NULL,
    contract_version text NOT NULL,
    args jsonb NOT NULL CHECK (jsonb_typeof(args) = 'object'),
    args_digest text NOT NULL CHECK (args_digest ~ '^[0-9a-f]{64}$'),
    allowed boolean NOT NULL,
    prerequisites_checked jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(prerequisites_checked) = 'array'),
    status text NOT NULL CHECK (status IN ('ok','error','refused','rejected','timeout','cancelled')),
    error_code text,
    repair_of_id uuid,
    handles_in text[] NOT NULL DEFAULT '{}',
    handles_out text[] NOT NULL DEFAULT '{}',
    evidence_ids uuid[] NOT NULL DEFAULT '{}',
    rows_returned integer CHECK (rows_returned >= 0),
    bytes_returned bigint CHECK (bytes_returned >= 0),
    truncated boolean NOT NULL DEFAULT false,
    as_of timestamptz,
    system_asof timestamptz NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    CHECK (finished_at IS NULL OR finished_at >= started_at),
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, agent_run_id, id),
    UNIQUE (workspace_id, agent_run_id, seq, attempt_no),
    FOREIGN KEY (workspace_id, agent_run_id) REFERENCES conv.agent_run(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, agent_run_id, repair_of_id)
        REFERENCES conv.tool_call(workspace_id, agent_run_id, id) ON DELETE RESTRICT
);

CREATE TABLE conv.feedback (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    message_id uuid NOT NULL,
    agent_run_id uuid,
    user_id uuid NOT NULL REFERENCES app.user_account(id) ON DELETE RESTRICT,
    polarity text NOT NULL CHECK (polarity IN ('like','dislike','cleared')),
    reason_tags text[] NOT NULL DEFAULT '{}',
    text text CHECK (char_length(text) <= 2000),
    target_kind text NOT NULL CHECK (target_kind IN ('message','part','widget_version')),
    target_id text NOT NULL,
    widget_versions_shown jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(widget_versions_shown) = 'array'),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, conversation_id) REFERENCES conv.conversation(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, conversation_id, message_id)
        REFERENCES conv.message(workspace_id, conversation_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, conversation_id, agent_run_id)
        REFERENCES conv.agent_run(workspace_id, conversation_id, id) ON DELETE RESTRICT
);
CREATE INDEX feedback_latest_target ON conv.feedback (workspace_id, user_id, message_id, target_kind, target_id, created_at DESC, id DESC);

CREATE TABLE conv.case (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    cluster_key text NOT NULL,
    message_id uuid NOT NULL,
    agent_run_id uuid,
    signal_names text[] NOT NULL DEFAULT '{}',
    route text,
    model_profile text,
    prompt_versions jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(prompt_versions) = 'object'),
    severity text NOT NULL,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    CHECK (last_seen_at >= first_seen_at),
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, message_id),
    FOREIGN KEY (workspace_id, message_id) REFERENCES conv.message(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, agent_run_id) REFERENCES conv.agent_run(workspace_id, id) ON DELETE RESTRICT
);

CREATE TABLE conv.signal (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL REFERENCES app.workspace(id) ON DELETE RESTRICT,
    name text NOT NULL,
    agent_run_id uuid,
    conversation_id uuid,
    message_id uuid,
    tool_call_id uuid,
    model_call_id uuid,
    widget_version_id uuid,
    trace_id text,
    span_id text,
    runtime_version text,
    prefix_hash text,
    model_profile text,
    details jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(details) = 'object' AND octet_length(details::text) <= 16384),
    case_id uuid,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, conversation_id) REFERENCES conv.conversation(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, agent_run_id) REFERENCES conv.agent_run(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, message_id) REFERENCES conv.message(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, tool_call_id) REFERENCES conv.tool_call(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, model_call_id) REFERENCES ops.model_call(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, case_id) REFERENCES conv.case(workspace_id, id) ON DELETE RESTRICT
);
CREATE INDEX signal_run_time ON conv.signal (workspace_id, agent_run_id, occurred_at);

-- Row and statement triggers also protect owners from accidental mutation.
DO $$
DECLARE table_name text;
BEGIN
    FOREACH table_name IN ARRAY ARRAY['conversation','message','agent_run','tool_call','feedback','case','signal'] LOOP
        EXECUTE format('CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE ON conv.%I FOR EACH ROW EXECUTE FUNCTION core.reject_change()', table_name);
        EXECUTE format('CREATE TRIGGER reject_truncate BEFORE TRUNCATE ON conv.%I FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()', table_name);
        EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON conv.%I FROM PUBLIC', table_name);
        EXECUTE format('ALTER TABLE conv.%I OWNER TO data_owner', table_name);
    END LOOP;
END $$;
