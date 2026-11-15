-- Frozen statistics provenance and serialized live-turn publication.
SET LOCAL ROLE view_owner;
CREATE FUNCTION agent_v.record_captures(record_ids uuid[]) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce(jsonb_agg(jsonb_build_object(
  'record_id',r.id,'reading_id',rd.id,'edition_id',ed.id,'evidence_id',ev.id,
  'fetch_id',f.id,'artifact_sha',ev.artifact_sha,'requested_uri',f.requested_uri,
  'captured_at',f.captured_at,'selector_type',ev.selector_type,'selector',ev.selector,
  'publisher',src.publisher_label,'title',ds.title,'known_from',r.known_from,
  'strength',ev.strength,'record',to_jsonb(r),'retention',ev.retention,
  'observation',(to_jsonb(o)-'kind')||jsonb_build_object('value_num',o.value_num::text,
   'valid_period',jsonb_build_object('start',lower(o.valid_period),'end',upper(o.valid_period)))) ORDER BY r.id),'[]')
 FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id
 JOIN stats.observation o ON o.id=r.id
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

-- Keep R's filesystem implementation; permit only system model artifacts for
-- the answering process. Publisher access remains with acquisition/document roles.
CREATE FUNCTION raw._agent_storage_only() RETURNS boolean LANGUAGE sql STABLE
SET search_path=pg_catalog AS $$
 SELECT pg_has_role(coalesce(nullif(current_setting('role'),'none'),session_user),'rail_agent_writer','MEMBER')
 AND NOT pg_has_role(coalesce(nullif(current_setting('role'),'none'),session_user),'acq_writer','MEMBER')
 AND NOT pg_has_role(coalesce(nullif(current_setting('role'),'none'),session_user),'doc_writer','MEMBER')
$$;
CREATE FUNCTION raw.model_artifact(p_sha text) RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER
SET search_path=pg_catalog AS $$
 SELECT to_jsonb(a) FROM raw.artifact a JOIN raw.source s ON s.id=a.source_id
 WHERE a.sha256=p_sha AND a.artifact_class IN ('model_response','trace') AND s.source_key='system-storage'
$$;
ALTER FUNCTION raw.storage_register(jsonb) RENAME TO _storage_register_before_live;
CREATE FUNCTION raw.storage_register(p jsonb) RETURNS raw.artifact LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
 IF raw._agent_storage_only() AND (
  p->>'artifact_class' NOT IN ('model_response','trace') OR p->>'durability'<>'unique_derived'
  OR p->>'retention_class'<>'unique_derived' OR p->>'source_artifact_sha' IS NOT NULL
  OR NOT EXISTS(SELECT FROM raw.source WHERE id=(p->>'source_id')::uuid AND source_key='system-storage')
  OR EXISTS(SELECT FROM raw.artifact WHERE sha256=p->>'sha256' AND raw.model_artifact(p->>'sha256') IS NULL)) THEN
  RAISE EXCEPTION 'model artifact scope refused' USING ERRCODE='42501';
 END IF;
 RETURN raw._storage_register_before_live(p);
END $$;
ALTER FUNCTION raw.storage_audit(text,text,jsonb,jsonb,jsonb,text) RENAME TO _storage_audit_before_live;
CREATE FUNCTION raw.storage_audit(p_sha text,p_action text,p_actor jsonb,p_params jsonb,p_result jsonb,p_reason text DEFAULT NULL)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF raw._agent_storage_only() AND (p_action<>'storage.access' OR raw.model_artifact(p_sha) IS NULL) THEN
  RAISE EXCEPTION 'model artifact audit scope refused' USING ERRCODE='42501';
 END IF;
 RETURN raw._storage_audit_before_live(p_sha,p_action,p_actor,p_params,p_result,p_reason);
END $$;
REVOKE ALL ON FUNCTION raw._agent_storage_only(),raw.model_artifact(text),raw.storage_register(jsonb),
 raw.storage_audit(text,text,jsonb,jsonb,jsonb,text) FROM PUBLIC;
REVOKE ALL ON FUNCTION raw._storage_register_before_live(jsonb) FROM acq_writer,doc_writer;
REVOKE ALL ON FUNCTION raw._storage_audit_before_live(text,text,jsonb,jsonb,jsonb,text) FROM acq_writer,doc_writer,admin_ops;
GRANT EXECUTE ON FUNCTION raw.storage_register(jsonb) TO acq_writer,doc_writer,rail_agent_writer;
GRANT EXECUTE ON FUNCTION raw.storage_audit(text,text,jsonb,jsonb,jsonb,text) TO acq_writer,doc_writer,admin_ops,rail_agent_writer;
GRANT USAGE ON SCHEMA raw TO rail_agent_writer;
GRANT EXECUTE ON FUNCTION raw.model_artifact(text),raw.storage_lock(text),raw.storage_write_lock(text) TO rail_agent_writer;
RESET ROLE;
-- CLI hosts admit one turn under the conversation lock. ST owns its own host.
SET ROLE data_owner;
CREATE FUNCTION conv.cli_admit(c jsonb, message jsonb, request_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old conv.agent_run; m jsonb; r jsonb;
BEGIN
 PERFORM serve._context(c-'agent_run_id'-'tool_call_id');
 PERFORM 1 FROM conv.conversation WHERE id=(c->>'conversation_id')::uuid
 AND workspace_id=(c->>'workspace_id')::uuid AND created_by=(c->>'user_id')::uuid FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'conversation owner required' USING ERRCODE='42501'; END IF;
 m:=conv.append_user_message(c||jsonb_build_object('agent_run_id',null,'tool_call_id',null),message);
 SELECT * INTO old FROM conv.agent_run WHERE conversation_id=(c->>'conversation_id')::uuid AND client_request_id=request_id;
 IF old.id IS NOT NULL THEN RETURN jsonb_build_object('run',to_jsonb(old),'message',m,'seen',true); END IF;
 IF EXISTS(SELECT FROM conv.agent_run WHERE conversation_id=(c->>'conversation_id')::uuid AND status='running') THEN
  RAISE EXCEPTION 'one active turn per conversation' USING ERRCODE='55000';
 END IF;
 r:=conv.start_run(c,jsonb_build_object('trigger_message_id',m->'id','client_request_id',request_id,
 'model_profile','configured','prompt_profile','evidence','budget_profile','standard',
 'prompt_manifest_version','1','runtime_version','live-turn/1'));
 RETURN jsonb_build_object('run',r,'message',m,'seen',false);
END $$;
REVOKE ALL ON FUNCTION conv.cli_admit(jsonb,jsonb,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION conv.cli_admit(jsonb,jsonb,text) TO rail_agent_writer;
RESET ROLE;
