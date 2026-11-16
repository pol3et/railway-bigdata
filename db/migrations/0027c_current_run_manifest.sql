-- Authorized TC/BE continuation: a claimed run registers its own fence.
-- The task's corpus remains frozen. Run/digest reader checks are unchanged.
SET ROLE data_owner;
ALTER TABLE serve.evidence_manifest DROP CONSTRAINT evidence_manifest_pkey;
ALTER TABLE serve.evidence_manifest ADD PRIMARY KEY(workspace_id,conversation_id,task_id,agent_run_id);
-- Retain the task/digest and run/digest uniqueness constraints and immutable /
-- live-commit triggers. The derived-result FK continues to name the exact run.

CREATE OR REPLACE FUNCTION serve.register_manifest(c jsonb,body jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE candidate jsonb; allowed jsonb:='{}'; family text; k text; v jsonb; prior serve.evidence_manifest;
 digest text; selection jsonb; result serve.derived_result; previous jsonb; widget serve.widget_version; continuation record;
BEGIN
 PERFORM serve._capability('rail_result_writer');
 PERFORM serve._context(c);
 PERFORM conv.guard_run(c,NULL);
 PERFORM serve._keys(body,ARRAY['version','source_asof','system_asof','catalogue','readings','captures','decisions','representations','selected_results'],
 ARRAY['version','source_asof','system_asof','catalogue','readings','captures','decisions','representations','selected_results']);
 IF body->'version'<>'2'::jsonb OR c->>'task_id' IS NULL OR c->>'agent_run_id' IS NULL
 OR (body->>'source_asof')::timestamptz IS DISTINCT FROM (c->>'source_asof')::timestamptz
 OR (body->>'system_asof')::timestamptz IS DISTINCT FROM (c->>'system_asof')::timestamptz
 OR jsonb_typeof(body->'selected_results')<>'array' THEN
  RAISE EXCEPTION 'invalid manifest scope/version/times' USING ERRCODE='22023';
 END IF;
 IF octet_length(body::text)>8388608 OR serve._manifest_entries(body)>100000 THEN
  RAISE EXCEPTION 'manifest bound exceeded' USING ERRCODE='54000';
 END IF;
 body:=serve._canonical_manifest(body);
 digest:=serve._digest(body);
 PERFORM pg_advisory_xact_lock(hashtextextended('manifest:'||(c->>'workspace_id')||(c->>'conversation_id')||(c->>'task_id'),0));
 SELECT * INTO prior FROM serve.evidence_manifest WHERE workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid AND task_id=(c->>'task_id')::uuid
 AND agent_run_id=(c->>'agent_run_id')::uuid;
 IF prior.sha IS NOT NULL THEN
  IF prior.sha<>digest OR prior.agent_run_id<>(c->>'agent_run_id')::uuid THEN
   RAISE EXCEPTION 'task manifest is already frozen' USING ERRCODE='42501';
  END IF;
  RETURN digest;
 END IF;
 -- A new run may only continue its explicitly claimed saved choice. Its
 -- frozen corpus/clocks cannot change; only selected-result closure can grow.
 IF EXISTS(SELECT FROM serve.evidence_manifest m WHERE m.workspace_id=(c->>'workspace_id')::uuid
  AND m.conversation_id=(c->>'conversation_id')::uuid AND m.task_id=(c->>'task_id')::uuid) THEN
  SELECT m.body,r.id result_id,m.sha INTO continuation
  FROM conv.widget_edit_task t JOIN serve.derived_result r
   ON r.handle=t.payload->>'manifest_handle' AND r.agent_run_id=t.origin_run_id
   AND r.workspace_id=t.workspace_id AND r.conversation_id=t.conversation_id AND r.revoked_at IS NULL
  JOIN serve.evidence_manifest m ON m.workspace_id=t.workspace_id AND m.conversation_id=t.conversation_id
   AND m.task_id=t.task_id AND m.agent_run_id=t.origin_run_id AND m.sha=r.evidence_manifest_sha
  WHERE t.workspace_id=(c->>'workspace_id')::uuid AND t.conversation_id=(c->>'conversation_id')::uuid
   AND t.task_id=(c->>'task_id')::uuid AND t.claimed_run_id=(c->>'agent_run_id')::uuid
   AND register_manifest.body->'selected_results' @> jsonb_build_array(jsonb_build_object('result_id',r.id,'manifest_sha',m.sha,'widget_ref',NULL))
  ORDER BY t.question_id LIMIT 1;
  IF NOT FOUND OR body-'selected_results' IS DISTINCT FROM continuation.body-'selected_results' THEN
   RAISE EXCEPTION 'continuation must select the unchanged frozen task' USING ERRCODE='42501';
  END IF;
 END IF;
 FOREACH family IN ARRAY ARRAY['catalogue','statistics','records','documents','decisions'] LOOP
  candidate:=serve._manifest_candidates(family,(body->>'source_asof')::timestamptz,(body->>'system_asof')::timestamptz);
  allowed:=serve._merge_manifest(allowed,candidate);
 END LOOP;
 -- An explicitly selected saved result pins its own identity and entire earlier
 -- manifest. Merely being in the same conversation grants no closure.
 FOR selection IN SELECT * FROM jsonb_array_elements(body->'selected_results') LOOP
  PERFORM serve._keys(selection,ARRAY['result_id','manifest_sha','widget_ref'],ARRAY['result_id','manifest_sha']);
  IF NOT selection ? 'widget_ref' THEN RAISE EXCEPTION 'widget_ref required (nullable)' USING ERRCODE='22023'; END IF;
  SELECT * INTO result FROM serve.derived_result WHERE id=(selection->>'result_id')::uuid
   AND workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid AND revoked_at IS NULL;
  IF result.id IS NULL OR result.evidence_manifest_sha IS DISTINCT FROM selection->>'manifest_sha' THEN
   RAISE EXCEPTION 'selected result manifest refused' USING ERRCODE='42501';
  END IF;
  IF selection->'widget_ref' IS NOT NULL AND selection->'widget_ref'<>'null'::jsonb THEN
   PERFORM serve._keys(selection->'widget_ref',ARRAY['widget_id','version','render_hash'],ARRAY['widget_id','version','render_hash']);
   SELECT * INTO widget FROM serve.widget_version WHERE workspace_id=result.workspace_id
    AND widget_id=(selection#>>'{widget_ref,widget_id}')::uuid AND version=(selection#>>'{widget_ref,version}')::integer
    AND result_id=result.id;
   -- The host verifies render_hash using the compiler for this pinned version.
   -- It is not the widget spec_hash; SQL validates and pins the version/result.
   IF widget.widget_id IS NULL OR coalesce(selection#>>'{widget_ref,render_hash}','') !~ '^[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'selected widget identity refused' USING ERRCODE='42501';
   END IF;
  END IF;
  SELECT DISTINCT m.body INTO STRICT previous FROM serve.evidence_manifest m WHERE m.workspace_id=result.workspace_id
   AND m.conversation_id=result.conversation_id AND m.sha=result.evidence_manifest_sha;
  PERFORM serve._manifest_subset(previous-'version'-'source_asof'-'system_asof'-'selected_results',
   body-'version'-'source_asof'-'system_asof'-'selected_results');
  allowed:=serve._merge_manifest(allowed,previous-'version'-'source_asof'-'system_asof'-'selected_results');
 END LOOP;
 PERFORM serve._manifest_subset(body-'version'-'source_asof'-'system_asof'-'selected_results',allowed);
 PERFORM serve._manifest_closure(body);
 INSERT INTO serve.evidence_manifest VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,
  (c->>'task_id')::uuid,(c->>'agent_run_id')::uuid,digest,body);
 RETURN digest;
END $$;
RESET ROLE;
