-- DC: M 3.12. Heads are MAX(version); no mutable head or browser-state table.
CREATE TABLE serve.derived_result (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    handle text NOT NULL UNIQUE CHECK (handle ~ '^h_[0-9a-f]{32}$'),
    conversation_id uuid NOT NULL,
    agent_run_id uuid,
    tool_call_id uuid,
    kind text NOT NULL CHECK (kind IN ('stats_query','analysis','search_hits','passage_window','record_detail','widget_execution')),
    normalised_args jsonb NOT NULL CHECK (jsonb_typeof(normalised_args) = 'object'),
    as_of timestamptz,
    source_asof timestamptz NOT NULL,
    source_time_basis text NOT NULL,
    system_asof timestamptz NOT NULL,
    engine text NOT NULL CHECK (engine = 'postgres'),
    engine_version text NOT NULL,
    catalog_refs jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(catalog_refs) = 'array'),
    columns jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(columns) = 'array'),
    status text NOT NULL CHECK (status IN ('success','partial','refused','failed')),
    output jsonb,
    output_artifact_sha text REFERENCES raw.artifact(sha256) ON DELETE RESTRICT,
    render_tables jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(render_tables) = 'object'),
    row_count integer NOT NULL CHECK (row_count BETWEEN 0 AND 50000),
    coverage jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(coverage) = 'object'),
    warnings jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(warnings) = 'array'),
    input_manifest_digest text NOT NULL CHECK (input_manifest_digest ~ '^[0-9a-f]{64}$'),
    output_digest text NOT NULL CHECK (output_digest ~ '^[0-9a-f]{64}$'),
    refreshed_from_id uuid,
    revoked_at timestamptz,
    executed_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((output IS NOT NULL) <> (output_artifact_sha IS NOT NULL)),
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, conversation_id, id),
    FOREIGN KEY (workspace_id, conversation_id) REFERENCES conv.conversation(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, agent_run_id) REFERENCES conv.agent_run(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, conversation_id, agent_run_id) REFERENCES conv.agent_run(workspace_id, conversation_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, tool_call_id) REFERENCES conv.tool_call(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, agent_run_id, tool_call_id) REFERENCES conv.tool_call(workspace_id, agent_run_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, conversation_id, refreshed_from_id) REFERENCES serve.derived_result(workspace_id, conversation_id, id) ON DELETE RESTRICT
);

CREATE TABLE serve.result_input (
    workspace_id uuid NOT NULL,
    result_id uuid NOT NULL,
    output_row_key text NOT NULL,
    output_column text NOT NULL,
    input_record_id uuid NOT NULL REFERENCES core.record(id) ON DELETE RESTRICT,
    role text NOT NULL CHECK (role IN ('value','base','denominator','weight','corroboration','definition_context','link')),
    decision_id uuid REFERENCES review.decision(id) ON DELETE RESTRICT,
    step_id text,
    PRIMARY KEY (result_id, output_row_key, output_column, input_record_id, role),
    CHECK ((role = 'link') = (decision_id IS NOT NULL)),
    FOREIGN KEY (workspace_id, result_id) REFERENCES serve.derived_result(workspace_id, id) ON DELETE RESTRICT
);

CREATE TABLE serve.widget (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL REFERENCES app.workspace(id) ON DELETE RESTRICT,
    created_by uuid NOT NULL REFERENCES app.user_account(id) ON DELETE RESTRICT,
    title text NOT NULL,
    origin_conversation_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, origin_conversation_id) REFERENCES conv.conversation(workspace_id, id) ON DELETE RESTRICT
);

CREATE TABLE serve.widget_version (
    widget_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    widget_version_id uuid NOT NULL UNIQUE DEFAULT uuidv7(),
    workspace_id uuid NOT NULL,
    parent_version integer,
    parent_version_id uuid,
    fork_from_widget_id uuid,
    fork_from_version integer,
    edit_id uuid NOT NULL,
    turn_id uuid,
    agent_run_id uuid,
    call_id uuid,
    actor text NOT NULL CHECK (actor IN ('user','agent','system')),
    actor_id uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    origin text NOT NULL CHECK (origin IN ('chat','control','undo','redo','revert','refresh','template','fork','param')),
    reverts jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(reverts) = 'array'),
    summary text NOT NULL CHECK (char_length(summary) <= 80 AND summary !~ E'[\r\n]'),
    operations jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(operations) = 'array'),
    inverse_operations jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(inverse_operations) = 'array'),
    coupled_updates jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(coupled_updates) = 'array'),
    item_changes jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(item_changes) = 'array'),
    spec jsonb NOT NULL CHECK (jsonb_typeof(spec) = 'object'),
    schema_version integer NOT NULL CHECK (schema_version > 0),
    spec_hash text NOT NULL CHECK (spec_hash ~ '^[0-9a-f]{64}$'),
    data_hash text NOT NULL CHECK (data_hash ~ '^[0-9a-f]{64}$'),
    metadata_hash text NOT NULL CHECK (metadata_hash ~ '^[0-9a-f]{64}$'),
    result_id uuid,
    diagnostics jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(diagnostics) = 'array'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (widget_id, version),
    UNIQUE (workspace_id, widget_id, version),
    UNIQUE (workspace_id, widget_version_id),
    UNIQUE (workspace_id, widget_id, version, widget_version_id),
    UNIQUE (workspace_id, widget_id, edit_id),
    CHECK ((version = 1 AND parent_version IS NULL AND parent_version_id IS NULL)
        OR (version > 1 AND parent_version IS NOT NULL AND parent_version = version - 1 AND parent_version_id IS NOT NULL)),
    CHECK ((fork_from_widget_id IS NULL) = (fork_from_version IS NULL)),
    FOREIGN KEY (workspace_id, widget_id) REFERENCES serve.widget(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, widget_id, parent_version, parent_version_id)
        REFERENCES serve.widget_version(workspace_id, widget_id, version, widget_version_id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, fork_from_widget_id, fork_from_version)
        REFERENCES serve.widget_version(workspace_id, widget_id, version) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, agent_run_id) REFERENCES conv.agent_run(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, agent_run_id, turn_id) REFERENCES conv.agent_run(workspace_id, id, task_id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, call_id) REFERENCES conv.tool_call(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, agent_run_id, call_id) REFERENCES conv.tool_call(workspace_id, agent_run_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, result_id) REFERENCES serve.derived_result(workspace_id, id) ON DELETE RESTRICT
);

CREATE TABLE serve.report (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    workspace_id uuid NOT NULL REFERENCES app.workspace(id) ON DELETE RESTRICT,
    created_by uuid NOT NULL REFERENCES app.user_account(id) ON DELETE RESTRICT,
    title text NOT NULL,
    visibility text NOT NULL DEFAULT 'workspace' CHECK (visibility = 'workspace'),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id)
);

CREATE TABLE serve.report_version (
    report_id uuid NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    workspace_id uuid NOT NULL,
    parent_version integer,
    name text,
    actor text NOT NULL CHECK (actor IN ('user','agent','system')),
    actor_id uuid REFERENCES app.user_account(id) ON DELETE RESTRICT,
    origin text NOT NULL CHECK (origin IN ('chat','control','undo','redo','revert','refresh','template','fork','param')),
    layout_hash text NOT NULL CHECK (layout_hash ~ '^[0-9a-f]{64}$'),
    links jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(links) = 'array'),
    note text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (report_id, version),
    UNIQUE (workspace_id, report_id, version),
    CHECK ((version = 1 AND parent_version IS NULL)
        OR (version > 1 AND parent_version IS NOT NULL AND parent_version = version - 1)),
    FOREIGN KEY (workspace_id, report_id) REFERENCES serve.report(workspace_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, report_id, parent_version)
        REFERENCES serve.report_version(workspace_id, report_id, version) ON DELETE RESTRICT
);

CREATE TABLE serve.report_item (
    report_id uuid NOT NULL,
    version integer NOT NULL,
    item_key text NOT NULL,
    workspace_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('widget','finding','note')),
    widget_id uuid,
    widget_version integer,
    payload jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(payload) = 'object'),
    layout jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(layout) = 'object'),
    settings jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(settings) = 'object'),
    PRIMARY KEY (report_id, version, item_key),
    CHECK ((kind = 'widget' AND widget_id IS NOT NULL AND widget_version IS NOT NULL)
        OR (kind <> 'widget' AND widget_id IS NULL AND widget_version IS NULL)),
    FOREIGN KEY (workspace_id, report_id, version)
        REFERENCES serve.report_version(workspace_id, report_id, version) ON DELETE RESTRICT,
    FOREIGN KEY (workspace_id, widget_id, widget_version)
        REFERENCES serve.widget_version(workspace_id, widget_id, version) ON DELETE RESTRICT
);

ALTER TABLE conv.conversation ADD CONSTRAINT conversation_report_fk
    FOREIGN KEY (workspace_id, report_id) REFERENCES serve.report(workspace_id, id) ON DELETE RESTRICT;
ALTER TABLE conv.signal ADD CONSTRAINT signal_widget_version_fk
    FOREIGN KEY (workspace_id, widget_version_id) REFERENCES serve.widget_version(workspace_id, widget_version_id) ON DELETE RESTRICT;

DO $$
DECLARE table_name text;
BEGIN
    FOREACH table_name IN ARRAY ARRAY['derived_result','result_input','widget','widget_version','report','report_version','report_item'] LOOP
        EXECUTE format('CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE ON serve.%I FOR EACH ROW EXECUTE FUNCTION core.reject_change()', table_name);
        EXECUTE format('CREATE TRIGGER reject_truncate BEFORE TRUNCATE ON serve.%I FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()', table_name);
        EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON serve.%I FROM PUBLIC', table_name);
        EXECUTE format('ALTER TABLE serve.%I OWNER TO data_owner', table_name);
    END LOOP;
END $$;
