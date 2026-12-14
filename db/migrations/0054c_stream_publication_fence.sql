-- The agent_run lock already fences result/widget publication against terminal
-- transitions. Do not also lock run_control: a heartbeat updates that row
-- independently, including after a REPEATABLE READ snapshot starts.
SET ROLE data_owner;

CREATE OR REPLACE FUNCTION conv._stream_write_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r conv.run_control;
BEGIN
 IF NEW.agent_run_id IS NULL THEN RETURN NEW; END IF;
 PERFORM 1 FROM conv.agent_run WHERE id=NEW.agent_run_id FOR UPDATE;
 -- Only the heartbeat can advance concurrently with this parent fence.
 -- Under REPEATABLE READ a visible heartbeat may be older, never newer, than
 -- the current one. Preserve the wall-clock freshness rule and fail closed
 -- if that snapshot has become too old; never lock a concurrently changed row.
 SELECT * INTO r FROM conv.run_control WHERE run_id=NEW.agent_run_id;
 IF FOUND AND (NOT r.active OR r.deadline_at<=clock_timestamp()
    OR r.heartbeat_at<clock_timestamp()-interval '15 seconds') THEN
  RAISE EXCEPTION 'stream producer ended' USING ERRCODE='55000';
 END IF;
 RETURN NEW;
END $$;

RESET ROLE;
