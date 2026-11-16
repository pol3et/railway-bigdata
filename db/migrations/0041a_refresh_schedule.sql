-- RF: immutable installed pins and bounded timer state; no canonical-write grant.
SET LOCAL ROLE data_owner;
CREATE TABLE ops.refresh_schedule (
 job_id uuid PRIMARY KEY REFERENCES ops.job(id),
 workspace_id uuid NOT NULL REFERENCES app.workspace(id),
 definition jsonb NOT NULL CHECK (jsonb_typeof(definition)='object'),
 recipe jsonb NOT NULL CHECK (jsonb_typeof(recipe)='object'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 resumed_at timestamptz,
 heartbeat_at timestamptz,
 paused_reason text
);
CREATE FUNCTION ops.guard_refresh_schedule() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF to_jsonb(NEW)-ARRAY['heartbeat_at','paused_reason','resumed_at'] IS DISTINCT FROM
    to_jsonb(OLD)-ARRAY['heartbeat_at','paused_reason','resumed_at'] THEN
  RAISE EXCEPTION 'Refresh definition is immutable' USING ERRCODE='55000';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER guard_update BEFORE UPDATE ON ops.refresh_schedule
 FOR EACH ROW EXECUTE FUNCTION ops.guard_refresh_schedule();
CREATE TRIGGER reject_removal BEFORE DELETE OR TRUNCATE ON ops.refresh_schedule
 FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();
GRANT SELECT ON ops.refresh_schedule TO job_runner,admin_ro;
GRANT UPDATE(heartbeat_at,paused_reason,resumed_at) ON ops.refresh_schedule TO job_runner;
RESET ROLE;
