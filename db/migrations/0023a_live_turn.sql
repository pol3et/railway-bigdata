-- Frozen statistics provenance and serialized live-turn publication.
SET LOCAL ROLE view_owner;
CREATE FUNCTION agent_v.record_captures(record_ids uuid[]) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce(jsonb_agg(jsonb_build_object(
  'record_id',r.id,'reading_id',rd.id,'edition_id',ed.id,'evidence_id',ev.id,
  'fetch_id',f.id,'artifact_sha',ev.artifact_sha,'requested_uri',f.requested_uri,
  'captured_at',f.captured_at,'selector_type',ev.selector_type,'selector',ev.selector,
  'publisher',src.publisher_label,'title',ds.title,'known_from',r.known_from,
  'strength',ev.strength) ORDER BY r.id),'[]')
 FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id
 JOIN core.edition ed ON ed.id=rd.edition_id
 JOIN core.dataset ds ON ds.id=ed.dataset_id
 JOIN raw.fetch f ON f.id=ed.first_fetch_id
 JOIN raw.source src ON src.id=ds.source_id
 JOIN raw.evidence ev ON ev.id=r.evidence_id
 WHERE r.id=ANY(record_ids) AND r.kind='observation' AND r.state='present'
 AND rd.status='published' AND rd.role='primary'
$$;
REVOKE ALL ON FUNCTION agent_v.record_captures(uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.record_captures(uuid[]) TO rail_record_reader;

RESET ROLE;
SET LOCAL ROLE data_owner;
CREATE FUNCTION conv.guard_run(c jsonb,expires_at timestamptz) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE state text;
BEGIN
 PERFORM serve._context(c);
 SELECT a.status INTO state FROM conv.agent_run a JOIN conv.conversation cv
 ON cv.id=a.conversation_id AND cv.workspace_id=a.workspace_id
 WHERE a.id=(c->>'agent_run_id')::uuid AND a.workspace_id=(c->>'workspace_id')::uuid
 AND a.conversation_id=(c->>'conversation_id')::uuid AND cv.created_by=(c->>'user_id')::uuid
 FOR UPDATE OF a;
 IF NOT FOUND THEN RAISE EXCEPTION 'run scope refused' USING ERRCODE='42501'; END IF;
 IF state<>'running' THEN RAISE EXCEPTION 'turn ended' USING ERRCODE='55000'; END IF;
 IF expires_at IS NOT NULL AND clock_timestamp()>=expires_at THEN
  RAISE EXCEPTION 'turn expired' USING ERRCODE='57014';
 END IF;
END $$;
REVOKE ALL ON FUNCTION conv.guard_run(jsonb,timestamptz) FROM PUBLIC;
GRANT USAGE ON SCHEMA conv TO rail_result_writer,rail_step_runner,rail_widget_writer;
GRANT EXECUTE ON FUNCTION conv.guard_run(jsonb,timestamptz)
 TO rail_agent_writer,rail_result_writer,rail_step_runner,rail_widget_writer;

-- Triggers are also checked at transaction commit. Holding the run row until
-- commit serializes a publication with the lifecycle owner's terminal update.
CREATE FUNCTION conv._live_commit_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE state text; expiry timestamptz;
BEGIN
 IF NEW.agent_run_id IS NULL THEN RETURN NEW; END IF;
 SELECT status INTO state FROM conv.agent_run WHERE id=NEW.agent_run_id FOR UPDATE;
 IF state IS DISTINCT FROM 'running' THEN
  RAISE EXCEPTION 'turn ended' USING ERRCODE='55000';
 END IF;
 expiry:=nullif(current_setting('rail.turn_expires_at',true),'')::timestamptz;
 IF expiry IS NOT NULL AND clock_timestamp()>=expiry THEN
  RAISE EXCEPTION 'turn expired' USING ERRCODE='57014';
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION conv._live_commit_guard() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER live_result_commit AFTER INSERT ON serve.derived_result
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION conv._live_commit_guard();
CREATE CONSTRAINT TRIGGER live_widget_commit AFTER INSERT ON serve.widget_version
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION conv._live_commit_guard();
RESET ROLE;
