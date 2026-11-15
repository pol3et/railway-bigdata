-- TEST ONLY: minimal DA/DB contracts while their branches are unfinished.
-- Never loaded by acceptance unless --dc-standins is explicitly selected.
DO $$ BEGIN
 IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'data_owner') THEN
  CREATE ROLE data_owner NOLOGIN;
 END IF;
END $$;
CREATE SCHEMA app;
CREATE SCHEMA ops;
CREATE SCHEMA raw;
CREATE SCHEMA acq;
CREATE SCHEMA core;
CREATE SCHEMA review;
CREATE SCHEMA conv;
CREATE SCHEMA serve;
ALTER SCHEMA conv OWNER TO data_owner;
ALTER SCHEMA serve OWNER TO data_owner;
CREATE FUNCTION core.reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'append-only' USING ERRCODE = '55000'; END $$;
CREATE TABLE app.workspace (
 id uuid PRIMARY KEY DEFAULT uuidv7(), slug text UNIQUE NOT NULL,
 name text NOT NULL, kind text NOT NULL
);
CREATE TABLE app.user_account (
 id uuid PRIMARY KEY DEFAULT uuidv7(), display_name text NOT NULL,
 platform_role text NOT NULL, status text NOT NULL DEFAULT 'active'
);
CREATE TABLE raw.artifact (sha256 text PRIMARY KEY);
CREATE TABLE core.record (id uuid PRIMARY KEY);
CREATE TABLE core.reading (id uuid PRIMARY KEY);
CREATE TABLE review.decision (id uuid PRIMARY KEY);
CREATE TABLE ops.run (
 id uuid PRIMARY KEY DEFAULT uuidv7(), workspace_id uuid NOT NULL,
 conversation_id uuid, agent_run_id uuid, UNIQUE (workspace_id, id)
);
CREATE TABLE ops.run_event (
 seq bigserial PRIMARY KEY, workspace_id uuid NOT NULL, conversation_id uuid
);
CREATE TABLE ops.model_call (
 id uuid PRIMARY KEY DEFAULT uuidv7(), workspace_id uuid NOT NULL,
 agent_run_id uuid, tool_call_id uuid, reading_id uuid, run_id uuid,
 role_label text, model_profile text, provider text, model_id text,
 prompt_version text, input_digest text, status text,
 UNIQUE (workspace_id, id)
);
CREATE TABLE ops.spend_entry (
 id uuid PRIMARY KEY DEFAULT uuidv7(), workspace_id uuid NOT NULL, agent_run_id uuid
);
CREATE TABLE acq.link_ref (id uuid PRIMARY KEY, found_in_record_id uuid);
CREATE TABLE acq.fetch_request (
 id uuid PRIMARY KEY, workspace_id uuid NOT NULL, conversation_id uuid
);
