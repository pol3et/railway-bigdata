-- DV: immutable answer-local offers and source/snapshot acquisition receipts.
SET LOCAL ROLE data_owner;
CREATE TABLE acq.fetch_offer (
 offer_id uuid PRIMARY KEY, workspace_id uuid NOT NULL, conversation_id uuid NOT NULL,
 origin_run_id uuid NOT NULL, link_id uuid NOT NULL REFERENCES acq.link_ref(link_id),
 snapshot_sha256 text NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 ask_id uuid NOT NULL, ask_version bigint NOT NULL, patch_ref uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(workspace_id,origin_run_id,link_id),
 UNIQUE(workspace_id,conversation_id,offer_id,link_id,snapshot_sha256),
 FOREIGN KEY(workspace_id,conversation_id,origin_run_id) REFERENCES conv.agent_run(workspace_id,conversation_id,id),
 FOREIGN KEY(workspace_id,conversation_id,ask_id,ask_version,patch_ref)
  REFERENCES conv.ask_patch(workspace_id,conversation_id,ask_id,version,patch_id)
);
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON acq.fetch_offer
 FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();
ALTER TABLE acq.fetch_request ADD COLUMN offer_id uuid, ADD COLUMN snapshot_sha256 text,
 ADD CONSTRAINT fetch_offer_scope_fk FOREIGN KEY(workspace_id,conversation_id,offer_id,link_id,snapshot_sha256)
 REFERENCES acq.fetch_offer(workspace_id,conversation_id,offer_id,link_id,snapshot_sha256),
 ADD CONSTRAINT fetch_browser_identity CHECK ((offer_id IS NULL AND snapshot_sha256 IS NULL)
  OR (offer_id IS NOT NULL AND snapshot_sha256 IS NOT NULL AND conversation_id IS NOT NULL));
CREATE UNIQUE INDEX fetch_source_snapshot ON acq.fetch_request
 (workspace_id,conversation_id,link_id,snapshot_sha256) WHERE snapshot_sha256 IS NOT NULL;

CREATE FUNCTION conv.fetch_offer_put(c jsonb,p jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rc conv.run_control; v conv.ask_version; pr conv.ask_patch; old acq.fetch_offer;
BEGIN
 PERFORM serve._keys(p,ARRAY['offer_id','workspace_id','conversation_id','origin_run_id','link_id','snapshot_sha256','stored_ask_ref','patch_ref'],
  ARRAY['offer_id','workspace_id','conversation_id','origin_run_id','link_id','snapshot_sha256','stored_ask_ref','patch_ref']);
 PERFORM serve._keys(p->'stored_ask_ref',ARRAY['ask_id','version'],ARRAY['ask_id','version']);
 rc:=conv._stream_lock(c);
 IF NOT rc.active OR rc.deadline_at<=clock_timestamp()
  OR p->>'workspace_id' IS DISTINCT FROM rc.workspace_id::text
  OR p->>'conversation_id' IS DISTINCT FROM rc.conversation_id::text
  OR p->>'origin_run_id' IS DISTINCT FROM rc.run_id::text THEN
  RAISE EXCEPTION 'offer unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO v FROM conv.ask_version WHERE workspace_id=rc.workspace_id AND conversation_id=rc.conversation_id
  AND ask_id=(p->'stored_ask_ref'->>'ask_id')::uuid AND version=(p->'stored_ask_ref'->>'version')::bigint
  AND origin_run_id=rc.run_id AND snapshot_sha256=p->>'snapshot_sha256' AND mode='answer';
 SELECT * INTO pr FROM conv.ask_patch WHERE workspace_id=v.workspace_id AND conversation_id=v.conversation_id
  AND ask_id=v.ask_id AND version=v.version AND patch_id=(p->>'patch_ref')::uuid
  AND patch='{}'::jsonb AND validation='compiled' AND kind='suggestion'
  AND proof->0->>'pipeline_sha256'=v.pipeline_sha256
  AND proof->0->>'snapshot_sha256'=v.snapshot_sha256;
 IF v.ask_id IS NULL OR pr.patch_id IS NULL OR NOT EXISTS(SELECT FROM acq.link_ref
  WHERE link_id=(p->>'link_id')::uuid AND origin<>'user_message') THEN
  RAISE EXCEPTION 'offer unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO old FROM acq.fetch_offer WHERE workspace_id=rc.workspace_id AND origin_run_id=rc.run_id AND link_id=(p->>'link_id')::uuid;
 IF FOUND THEN
  IF old.offer_id<>(p->>'offer_id')::uuid OR old.ask_id<>v.ask_id OR old.ask_version<>v.version
   OR old.patch_ref<>pr.patch_id OR old.snapshot_sha256<>v.snapshot_sha256 THEN
   RAISE EXCEPTION 'offer differs' USING ERRCODE='40001'; END IF;
  RETURN old.offer_id;
 END IF;
 INSERT INTO acq.fetch_offer(offer_id,workspace_id,conversation_id,origin_run_id,link_id,snapshot_sha256,ask_id,ask_version,patch_ref)
 VALUES((p->>'offer_id')::uuid,rc.workspace_id,rc.conversation_id,rc.run_id,(p->>'link_id')::uuid,
  v.snapshot_sha256,v.ask_id,v.version,pr.patch_id);
 RETURN (p->>'offer_id')::uuid;
END $$;

CREATE FUNCTION conv.fetch_offer_get(c jsonb,conversation uuid,offer uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE value acq.fetch_offer;
BEGIN
 PERFORM conv._stream_scope(c,conversation);
 SELECT * INTO value FROM acq.fetch_offer WHERE workspace_id=(c->>'workspace_id')::uuid
  AND conversation_id=conversation AND offer_id=offer;
 IF value.offer_id IS NULL OR NOT EXISTS(SELECT FROM conv.stream_event e,
  LATERAL jsonb_array_elements(coalesce(e.event->'data'->'next_actions','[]')) action
  WHERE e.workspace_id=value.workspace_id AND e.run_id=value.origin_run_id AND e.event->>'type'='data-answer'
   AND action->>'kind'='fetch_source' AND action->>'ref'=value.offer_id::text) THEN
  RAISE EXCEPTION 'offer unavailable' USING ERRCODE='42501'; END IF;
 RETURN jsonb_build_object('offer_id',value.offer_id,'workspace_id',value.workspace_id,'conversation_id',value.conversation_id,
  'origin_run_id',value.origin_run_id,'link_id',value.link_id,'snapshot_sha256',value.snapshot_sha256,
  'stored_ask_ref',jsonb_build_object('ask_id',value.ask_id,'version',value.ask_version),'patch_ref',value.patch_ref);
END $$;
REVOKE ALL ON FUNCTION conv.fetch_offer_put(jsonb,jsonb),conv.fetch_offer_get(jsonb,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION conv.fetch_offer_put(jsonb,jsonb) TO rail_agent_writer;
GRANT EXECUTE ON FUNCTION conv.fetch_offer_get(jsonb,uuid,uuid) TO app_rw,rail_fetch_host;
GRANT EXECUTE ON FUNCTION conv.stream_fetch_scope(jsonb,uuid) TO rail_fetch_host;
GRANT USAGE ON SCHEMA conv TO rail_fetch_host;
GRANT INSERT(offer_id,snapshot_sha256) ON acq.fetch_request TO rail_fetch_host;
GRANT SELECT(id,first_fetch_id,captured_at) ON core.edition TO rail_fetch_host;
GRANT SELECT(edition_id,fetch_id) ON core.edition_capture TO rail_fetch_host;
GRANT SELECT(id,run_id,source_id,request_key,artifact_sha,captured_at,outcome) ON raw.fetch TO rail_fetch_host;

CREATE INDEX fetch_link_record ON acq.link_ref(found_in_record_id,link_id)
 WHERE origin='document_link' AND found_in_record_id IS NOT NULL;
CREATE FUNCTION conv.fetch_offer_candidates(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rc conv.run_control; h text; result_id uuid; ids uuid[]:='{}'; result jsonb;
BEGIN
 PERFORM serve._keys(p,ARRAY['pipeline_sha256','handles'],ARRAY['pipeline_sha256','handles']);
 IF p->>'pipeline_sha256' !~ '^[0-9a-f]{64}$' OR jsonb_typeof(p->'handles') IS DISTINCT FROM 'array'
  OR jsonb_array_length(p->'handles')>100 THEN
  RAISE EXCEPTION 'invalid fetch selection' USING ERRCODE='22023'; END IF;
 rc:=conv._stream_lock(c);
 IF NOT rc.active OR rc.deadline_at<=clock_timestamp() THEN
  RAISE EXCEPTION 'producer ended' USING ERRCODE='55000'; END IF;
 IF c->>'workspace_id' IS DISTINCT FROM rc.workspace_id::text
  OR c->>'conversation_id' IS DISTINCT FROM rc.conversation_id::text
  OR c->>'task_id' IS DISTINCT FROM rc.context->>'task_id' THEN
  RAISE EXCEPTION 'scope refused' USING ERRCODE='42501'; END IF;
 FOR h IN SELECT jsonb_array_elements_text(p->'handles') LOOP
  SELECT r.id INTO result_id FROM serve.derived_result r
   WHERE r.handle=h AND r.workspace_id=rc.workspace_id AND r.conversation_id=rc.conversation_id
    AND r.agent_run_id=rc.run_id AND r.revoked_at IS NULL AND r.kind IN ('stats_query','analysis')
    AND r.status IN ('success','partial') AND r.evidence_manifest_sha IS NOT NULL
    AND r.render_tables->>'pipeline_sha256'=p->>'pipeline_sha256'
    AND r.render_tables->>'task_id'=rc.context->>'task_id';
  IF result_id IS NULL THEN RAISE EXCEPTION 'result unavailable' USING ERRCODE='42501'; END IF;
  ids:=array_append(ids,result_id);
 END LOOP;
 SELECT coalesce(jsonb_agg(link_id ORDER BY link_id),'[]') INTO result FROM (
  SELECT DISTINCT l.link_id FROM serve.result_input i JOIN acq.link_ref l ON l.found_in_record_id=i.input_record_id
   WHERE i.workspace_id=rc.workspace_id AND i.result_id=ANY(ids) AND l.origin='document_link'
    AND l.first_seen_at<=(rc.context->>'system_asof')::timestamptz
   ORDER BY l.link_id LIMIT 3) q;
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION conv.fetch_offer_candidates(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION conv.fetch_offer_candidates(jsonb,jsonb) TO rail_agent_writer;
RESET ROLE;
