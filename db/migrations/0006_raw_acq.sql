SET LOCAL ROLE data_owner;
CREATE TABLE raw.source (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    source_key text NOT NULL UNIQUE CHECK (btrim(source_key)<>''),
    publisher_label text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('statistical','registry','document','news','legacy_output')),
    home_url text,
    licence_note text,
    reuse_class text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE raw.artifact (
    sha256 text PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    byte_count bigint NOT NULL CHECK (byte_count>=0),
    media_type text NOT NULL CHECK (btrim(media_type)<>''),
    storage_key text NOT NULL UNIQUE,
    artifact_class text NOT NULL CHECK (artifact_class IN ('publisher_response','document_original','package',
        'notice','warc','robots_txt','terms_page','page_image','figure_crop','parse_output','ocr_words',
        'model_response','trace_log','legacy_export','geometry','upload')),
    durability text NOT NULL CHECK (durability IN ('original','regenerable','unique_derived')),
    stored_by_run_id uuid REFERENCES ops.run(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    stored_at timestamptz NOT NULL DEFAULT now(),
    CHECK (storage_key='sha256/'||substr(sha256,1,2)||'/'||substr(sha256,3,2)||'/'||sha256)
);
-- PD-C lifecycle/source fields are owned by R in 0018e_storage_register.sql.
CREATE TABLE acq.host_policy (
    host text NOT NULL CHECK (host=lower(host) AND host ~ '^[a-z0-9][a-z0-9.-]*$'),
    valid_from timestamptz NOT NULL DEFAULT now(),
    politeness jsonb NOT NULL CHECK (jsonb_typeof(politeness)='object'),
    rights_mode text NOT NULL DEFAULT 'keep_full_excerpt_link',
    excerpt_max_chars integer NOT NULL DEFAULT 300 CHECK (excerpt_max_chars>0),
    url_template text,
    expected_rhythm text,
    in_registry boolean NOT NULL DEFAULT false,
    PRIMARY KEY (host,valid_from)
);
CREATE TABLE acq.rights_check (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    host text NOT NULL,
    url text NOT NULL,
    robots_artifact_sha text REFERENCES raw.artifact(sha256) ON DELETE RESTRICT ON UPDATE RESTRICT,
    tdmrep_status text,
    tdm_header text,
    tdm_meta text,
    content_signal text,
    terms_url text,
    terms_review_status text,
    rights_case text NOT NULL DEFAULT 'R3' CHECK (rights_case IN ('R0','R1','R2','R3','R4')),
    policy_version text NOT NULL DEFAULT 'keep-full-excerpt-link/1',
    retention text NOT NULL DEFAULT 'original_bytes'
        CHECK (retention IN ('original_bytes','excerpt_only','transcription','metadata_only')),
    display text NOT NULL DEFAULT 'excerpt' CHECK (display IN ('full','excerpt','link_only')),
    checked_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE acq.rights_check IS
    'F19 default retains full bytes, displays cited excerpts with links; public-body documents use full display. No opt-out detection in this cut.';
CREATE TABLE raw.fetch (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    source_id uuid NOT NULL REFERENCES raw.source(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    run_id uuid REFERENCES ops.run(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    request_key text NOT NULL,
    requested_uri text NOT NULL,
    request jsonb NOT NULL CHECK (jsonb_typeof(request)='object'),
    trigger text NOT NULL CHECK (trigger IN ('scheduled','backfill','on_request','manual','legacy_capture')),
    capture_kind text NOT NULL CHECK (capture_kind IN ('http','local_import','legacy_capture')),
    conditional_request boolean NOT NULL DEFAULT false,
    http_status integer CHECK (http_status BETWEEN 100 AND 599),
    response_headers jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(response_headers)='object'),
    outcome text NOT NULL CHECK (outcome IN ('new_bytes','unchanged','not_modified','failed')),
    artifact_sha text REFERENCES raw.artifact(sha256) ON DELETE RESTRICT ON UPDATE RESTRICT,
    prior_fetch_id uuid REFERENCES raw.fetch(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    upstream_version text,
    semantic_hash text CHECK (semantic_hash ~ '^[0-9a-f]{64}$'),
    rights_check_id uuid REFERENCES acq.rights_check(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    publisher_updated_raw text,
    failure_code text,
    captured_at timestamptz NOT NULL DEFAULT now(),
    capture_precision text NOT NULL DEFAULT 'instant' CHECK (capture_precision IN ('instant','day','month','year','unknown')),
    UNIQUE (source_id,id,artifact_sha),
    FOREIGN KEY (source_id,prior_fetch_id,artifact_sha) REFERENCES raw.fetch(source_id,id,artifact_sha)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
    CHECK ((outcome='failed')=(artifact_sha IS NULL)),
    CHECK (outcome<>'not_modified' OR (http_status IS NOT NULL AND http_status=304 AND prior_fetch_id IS NOT NULL)),
    CHECK (http_status IS DISTINCT FROM 304 OR outcome='not_modified'),
    CHECK (prior_fetch_id IS NULL OR prior_fetch_id<>id)
);
CREATE INDEX fetch_source_time ON raw.fetch(source_id,captured_at);
CREATE TABLE raw.evidence (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    artifact_sha text NOT NULL REFERENCES raw.artifact(sha256) ON DELETE RESTRICT ON UPDATE RESTRICT,
    selector_type text NOT NULL CHECK (btrim(selector_type)<>''),
    selector jsonb NOT NULL CHECK (jsonb_typeof(selector)='object'),
    selector_digest text NOT NULL CHECK (selector_digest ~ '^[0-9a-f]{64}$'),
    quote_exact text,
    text_artifact_sha text REFERENCES raw.artifact(sha256) ON DELETE RESTRICT ON UPDATE RESTRICT,
    original_locator jsonb CHECK (jsonb_typeof(original_locator)='object'),
    retention text NOT NULL CHECK (retention IN ('original_bytes','excerpt_only','transcription','metadata_only')),
    display text NOT NULL CHECK (display IN ('full','excerpt','link_only')),
    strength text NOT NULL CHECK (strength IN ('text_layer_verified','native_verified','text_layer_unchecked','ocr_read','model_read','generated')),
    created_by_run_id uuid REFERENCES ops.run(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (artifact_sha,selector_digest)
);
CREATE TABLE acq.link_ref (
    link_id uuid PRIMARY KEY DEFAULT uuidv7(),
    url text NOT NULL,
    host text NOT NULL,
    origin text NOT NULL CHECK (origin IN ('document_link','registry_candidate','user_message')),
    found_in_artifact_sha text REFERENCES raw.artifact(sha256) ON DELETE RESTRICT ON UPDATE RESTRICT,
    found_in_record_id uuid, -- DC adds the core.record cross-group key in 0016.
    locator jsonb CHECK (jsonb_typeof(locator)='object'),
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    CHECK (num_nonnulls(found_in_artifact_sha,found_in_record_id)<=1),
    CHECK (origin<>'document_link' OR num_nonnulls(found_in_artifact_sha,found_in_record_id)=1)
);
CREATE TABLE acq.fetch_request (
    id uuid PRIMARY KEY DEFAULT uuidv7(),
    request_id uuid NOT NULL UNIQUE,
    link_id uuid NOT NULL REFERENCES acq.link_ref(link_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    reason text,
    workspace_id uuid NOT NULL REFERENCES app.workspace(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    conversation_id uuid, -- DC installs the workspace-scoped conv key in 0016.
    requested_by_kind text NOT NULL CHECK (requested_by_kind IN ('user','agent','admin','system')),
    requested_by_user_id uuid REFERENCES app.user_account(id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    root_run_id uuid,
    refusal_code text,
    requested_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id,id),
    FOREIGN KEY (workspace_id,root_run_id) REFERENCES ops.run(workspace_id,id) ON DELETE RESTRICT ON UPDATE RESTRICT,
    CHECK (num_nonnulls(root_run_id,refusal_code)=1)
);

-- These endpoints exist now; keys to core/conv are intentionally left to 0016.
ALTER TABLE ops.run ADD CONSTRAINT run_log_artifact_fk FOREIGN KEY (log_artifact_sha)
    REFERENCES raw.artifact(sha256) ON DELETE RESTRICT ON UPDATE RESTRICT;
ALTER TABLE ops.model_call ADD CONSTRAINT model_call_response_artifact_fk FOREIGN KEY (response_artifact_sha)
    REFERENCES raw.artifact(sha256) ON DELETE RESTRICT ON UPDATE RESTRICT;
ALTER TABLE ops.model_call ADD CONSTRAINT model_call_capability_artifact_fk FOREIGN KEY (capability_record_sha)
    REFERENCES raw.artifact(sha256) ON DELETE RESTRICT ON UPDATE RESTRICT;
DO $$ DECLARE relation text; BEGIN
    FOREACH relation IN ARRAY ARRAY['raw.source','raw.artifact','raw.fetch','raw.evidence',
        'acq.host_policy','acq.rights_check','acq.link_ref','acq.fetch_request'] LOOP
        EXECUTE format('CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON %s
            FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()',relation);
    END LOOP;
END $$;
RESET ROLE;
