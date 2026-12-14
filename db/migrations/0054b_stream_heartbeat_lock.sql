-- A heartbeat renews the producer's control row, independently of the
-- agent_run row held by guarded evidence publication until commit.
SET ROLE data_owner;

CREATE OR REPLACE FUNCTION conv.stream_heartbeat(c jsonb,token uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r conv.run_control;
BEGIN
 SELECT * INTO r FROM conv.run_control WHERE run_id=(c->>'agent_run_id')::uuid;
 PERFORM conv._stream_scope(c,r.conversation_id);
 -- Terminal operations still take agent_run then run_control. Heartbeat
 -- takes only run_control and checks the current lease after locking it.
 SELECT * INTO r FROM conv.run_control WHERE run_id=r.run_id FOR UPDATE;
 IF NOT FOUND OR NOT r.active OR r.lease_token IS DISTINCT FROM token
    OR r.deadline_at<=clock_timestamp()
    OR r.heartbeat_at<clock_timestamp()-interval '15 seconds' THEN
  RETURN false;
 END IF;
 UPDATE conv.run_control SET heartbeat_at=clock_timestamp() WHERE run_id=r.run_id;
 RETURN true;
END $$;

RESET ROLE;
