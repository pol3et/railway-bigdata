-- TF integration / K8: bound the exact occurrence join without weakening it.
SET ROLE data_owner;
CREATE INDEX edition_observation_capture_lookup
 ON stats.edition_observation(reading_id,observation_id) INCLUDE(evidence_id)
 WHERE state='present';
RESET ROLE;

SET ROLE data_owner;
CREATE OR REPLACE FUNCTION serve._result_manifest(c jsonb,p jsonb,inputs jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; item jsonb;
BEGIN
 IF p->>'evidence_manifest_sha' IS NULL THEN
  IF EXISTS(SELECT FROM serve.evidence_manifest WHERE workspace_id=(c->>'workspace_id')::uuid
   AND conversation_id=(c->>'conversation_id')::uuid AND (task_id=(c->>'task_id')::uuid OR agent_run_id=(c->>'agent_run_id')::uuid)) THEN
   RAISE EXCEPTION 'manifest digest required for this task' USING ERRCODE='42501';
  END IF;
  RETURN NULL;
 END IF;
 b:=serve._manifest(c,p->>'evidence_manifest_sha');
 IF (b->>'source_asof')::timestamptz IS DISTINCT FROM (c->>'source_asof')::timestamptz
 OR (b->>'system_asof')::timestamptz IS DISTINCT FROM (c->>'system_asof')::timestamptz THEN
  RAISE EXCEPTION 'result clocks differ from manifest' USING ERRCODE='42501';
 END IF;
 IF c->>'agent_run_id' IS NULL AND NOT EXISTS(SELECT FROM serve.derived_result r
  WHERE r.id=(p->>'refreshed_from_id')::uuid AND r.workspace_id=(c->>'workspace_id')::uuid
  AND r.conversation_id=(c->>'conversation_id')::uuid AND r.revoked_at IS NULL
  AND r.evidence_manifest_sha=p->>'evidence_manifest_sha') THEN
  RAISE EXCEPTION 'direct control must retain source manifest' USING ERRCODE='42501';
 END IF;
 -- Hashable set difference replaces one linear JSON containment scan per row.
 -- Cast through uuid exactly as before; duplicates remain valid lineage rows.
 IF EXISTS(
  SELECT jsonb_build_array((i->>'input_record_id')::uuid)->0 FROM jsonb_array_elements(inputs) i
  EXCEPT SELECT value FROM jsonb_array_elements(b#>'{representations,records}')
 ) THEN RAISE EXCEPTION 'result lineage outside task manifest' USING ERRCODE='42501'; END IF;
 FOR item IN SELECT * FROM jsonb_array_elements(inputs) i WHERE i->>'role'='link' LOOP
  IF item->>'role'='link' AND NOT EXISTS(SELECT FROM review.decision d JOIN review.item i ON i.id=d.item_id
   WHERE d.id=(item->>'decision_id')::uuid AND i.subject_record_id=(item->>'input_record_id')::uuid
   AND d.label='accept' AND b->'decisions' @> jsonb_build_array(d.id)) THEN
   RAISE EXCEPTION 'link decision outside task manifest' USING ERRCODE='42501';
  END IF;
 END LOOP;
 IF c->>'agent_run_id' IS NOT NULL AND p->>'refreshed_from_id' IS NOT NULL AND NOT EXISTS(SELECT FROM jsonb_array_elements(b->'selected_results') s
  WHERE s->>'result_id'=p->>'refreshed_from_id') THEN
  RAISE EXCEPTION 'prior result not selected in manifest' USING ERRCODE='42501';
 END IF;
 RETURN b;
END $$;

RESET ROLE;

SET ROLE data_owner;
CREATE OR REPLACE FUNCTION serve.save_result(c jsonb,p jsonb,inputs jsonb DEFAULT '[]') RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rowdata jsonb; old serve.derived_result; rid uuid; item jsonb; outrows integer; has_manifest boolean;
BEGIN
 PERFORM serve._context(c);
 has_manifest:=serve._result_manifest(c,p,inputs) IS NOT NULL;
 PERFORM serve._keys(p,ARRAY['kind','normalised_args','as_of','source_time_basis','engine_version','catalog_refs',
  'evidence_manifest_sha','columns','status','output','output_artifact_sha','render_tables','row_count','coverage','warnings','refreshed_from_id'],
  ARRAY['kind','normalised_args','source_time_basis','engine_version','status','row_count']);
 IF c->>'source_asof' IS NULL OR c->>'system_asof' IS NULL OR jsonb_typeof(inputs) IS DISTINCT FROM 'array' THEN
  RAISE EXCEPTION 'resolved times and lineage required' USING ERRCODE='22023';
 END IF;
 IF p ? 'output' AND p->'output'<>'null'::jsonb THEN
  outrows:=CASE WHEN jsonb_typeof(p->'output')='array' THEN jsonb_array_length(p->'output') ELSE 1 END;
  IF (p->>'row_count')::integer<>outrows THEN RAISE EXCEPTION 'row_count differs from stored output' USING ERRCODE='22023'; END IF;
 END IF;
 rid:=serve._identity(c,'result');
 PERFORM pg_advisory_xact_lock(hashtextextended(rid::text,0));
 SELECT * INTO old FROM serve.derived_result WHERE id=rid;
 rowdata:=p||jsonb_build_object('workspace_id',c->'workspace_id','conversation_id',c->'conversation_id',
  'agent_run_id',c->'agent_run_id','tool_call_id',c->'tool_call_id','source_asof',c->'source_asof',
  'system_asof',c->'system_asof','engine','postgres','input_manifest_digest',serve._digest(inputs),
  'output_digest',serve._digest(coalesce(p->'output',p->'output_artifact_sha')));
 IF old.id IS NOT NULL THEN
  IF old.revoked_at IS NOT NULL THEN RAISE EXCEPTION 'handle revoked' USING ERRCODE='42501'; END IF;
  IF NOT serve._matches(to_jsonb(old),rowdata,'serve.derived_result') THEN RAISE EXCEPTION 'idempotency payload mismatch' USING ERRCODE='22023'; END IF;
  RETURN jsonb_build_object('id',old.id,'handle',old.handle);
 END IF;
 rowdata:=rowdata||jsonb_build_object('id',rid,'handle','h_'||replace(gen_random_uuid()::text,'-',''));
 rowdata:=serve._insert('serve.derived_result',rowdata);
 FOR item IN SELECT value FROM jsonb_array_elements(inputs) LOOP
  PERFORM serve._keys(item,ARRAY['output_row_key','output_column','input_record_id','role','decision_id','step_id'],
   ARRAY['output_row_key','output_column','input_record_id','role']);
  IF NOT has_manifest AND item->>'role'='link' AND NOT EXISTS(
   SELECT FROM fact.link_status_at((c->>'system_asof')::timestamptz) ls
   JOIN core.record r ON r.id=ls.assertion_id
   JOIN core.readings_at((c->>'system_asof')::timestamptz) rd ON rd.id=r.reading_id
   WHERE ls.assertion_id=(item->>'input_record_id')::uuid AND ls.decision_id=(item->>'decision_id')::uuid
    AND ls.status IN ('human_accepted','policy_accepted') AND r.state='present'
    AND r.known_from<=(c->>'source_asof')::timestamptz) THEN
   RAISE EXCEPTION 'link lineage requires the accepted decision at system time' USING ERRCODE='22023';
  END IF;
 END LOOP;
 -- All envelopes above are checked before one typed insert. Table constraints,
 -- foreign keys and transaction/commit guards remain the same as scalar writes.
 INSERT INTO serve.result_input(workspace_id,result_id,output_row_key,output_column,input_record_id,role,decision_id,step_id)
 SELECT (c->>'workspace_id')::uuid,rid,x.output_row_key,x.output_column,x.input_record_id,x.role,x.decision_id,x.step_id
 FROM jsonb_to_recordset(inputs) x(output_row_key text,output_column text,input_record_id uuid,role text,decision_id uuid,step_id text);
 RETURN jsonb_build_object('id',rid,'handle',rowdata->'handle');
END $$;

RESET ROLE;
