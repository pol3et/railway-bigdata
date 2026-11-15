-- EH: durable dispatch receipts; no model or runtime receives evaluation truth.
SET ROLE data_owner;
CREATE FUNCTION eval.claim_trial(c jsonb,t jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE truth jsonb; identity text; prior ops.admin_action; result jsonb; k text;
BEGIN
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'trial admission requires READ COMMITTED'; END IF;
 PERFORM serve._context(c,false);
 PERFORM serve._keys(t,ARRAY['experiment_id','case_id','case_version','arm','repeat','run_id','case_sha256','config_sha256','corpus_sha256','start_state_sha256'],
  ARRAY['experiment_id','case_id','case_version','arm','repeat','run_id','case_sha256','config_sha256','corpus_sha256','start_state_sha256']);
 IF nullif(btrim(t->>'experiment_id'),'') IS NULL OR t->>'arm' NOT IN ('engine','lexical')
 OR (t->>'repeat')!~'^[1-9][0-9]*$' OR (t->>'repeat')::integer>100 OR (t->>'case_version')!~'^[1-9][0-9]*$' THEN
  RAISE EXCEPTION 'invalid trial identity';
 END IF;
 PERFORM (t->>'run_id')::uuid;
 FOREACH k IN ARRAY ARRAY['case_sha256','config_sha256','corpus_sha256','start_state_sha256'] LOOP
  IF t->>k !~ '^[0-9a-f]{64}$' THEN RAISE EXCEPTION 'invalid trial digest'; END IF;
 END LOOP;
 SELECT payload INTO truth FROM eval.case_pool WHERE case_id=t->>'case_id' AND case_version=(t->>'case_version')::integer;
 IF truth IS NULL OR truth->>'set_role'='sealed_final' OR truth->>'human_confirmed'<>'true'
 OR review.digest(truth)<>t->>'case_sha256' OR truth->>'corpus_sha256'<>t->>'corpus_sha256'
 OR truth->>'start_state_sha256'<>t->>'start_state_sha256' THEN RAISE EXCEPTION 'unknown, changed or sealed trial truth'; END IF;
 identity:=review.digest(jsonb_build_array(c->>'workspace_id',t->>'experiment_id',t->>'case_id',t->'case_version',t->>'arm',t->'repeat'));
 PERFORM pg_advisory_xact_lock(hashtextextended('eval.trial:'||identity,0));
 SELECT * INTO prior FROM ops.admin_action WHERE action='eval.trial' AND target_id=identity AND workspace_id=(c->>'workspace_id')::uuid;
 IF FOUND THEN
  IF prior.params-'run_id' IS DISTINCT FROM t-'run_id' THEN RAISE EXCEPTION 'trial configuration or frozen input changed'; END IF;
  RETURN prior.result||'{"admitted":false}'::jsonb;
 END IF;
 result:=jsonb_build_object('admitted',true,'run_id',t->>'run_id');
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,'eval.trial','evaluation_trial',identity,(t->>'run_id')::uuid,t,result);
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION eval.claim_trial(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.claim_trial(jsonb,jsonb) TO rail_eval_runner;

CREATE OR REPLACE FUNCTION eval.run_audit(c jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM serve._context(c);
 RETURN jsonb_build_object(
 'attempts',coalesce((SELECT jsonb_agg(jsonb_build_object('id',id,'usage_known',usage_known,'status',status,
  'input_digest',input_digest,'prompt_version',prompt_version,'prefix_hash',prefix_hash,'model_profile',model_profile,
  'model_id',model_id,'model_revision',model_revision,'response_sha256',response_artifact_sha,'capability_record_sha',capability_record_sha)
  ORDER BY created_at,id) FROM ops.model_call WHERE workspace_id=(c->>'workspace_id')::uuid AND agent_run_id=(c->>'agent_run_id')::uuid),'[]'),
 'reservations',coalesce((SELECT jsonb_agg(jsonb_build_object('id',a.request_id,'input_digest',a.params->>'input_digest',
  'prompt_version',a.params->>'prompt_version','model_id',a.params->>'model_id',
  'unresolved',NOT EXISTS(SELECT FROM ops.model_call m WHERE m.id=a.request_id)) ORDER BY a.at,a.id)
  FROM ops.admin_action a WHERE a.workspace_id=(c->>'workspace_id')::uuid AND a.action='model_attempt_started'
   AND a.params#>>'{run_ref,agent_run_id}'=c->>'agent_run_id' AND a.params->>'admitted'='true'),'[]'),
 'widgets',coalesce((SELECT jsonb_agg(jsonb_build_object('widget_id',w.widget_id,'version',w.version,'spec',w.spec,
  'parent_version',w.parent_version,'operations',w.operations,'result_id',w.result_id,
  'operation',CASE WHEN w.origin='undo' THEN 'undo' WHEN w.version=1 THEN 'create'
    WHEN tc.tool_name='step_rescale' THEN 'rescale' WHEN tc.tool_name='step_append' THEN 'append'
    WHEN tc.tool_name='widget_annotate' THEN 'annotate' ELSE 'unknown' END)
  ORDER BY w.created_at,w.widget_id,w.version) FROM serve.widget_version w
  LEFT JOIN conv.tool_call tc ON tc.workspace_id=w.workspace_id AND tc.id=w.call_id
  WHERE w.workspace_id=(c->>'workspace_id')::uuid AND w.agent_run_id=(c->>'agent_run_id')::uuid),'[]'));
END $$;
REVOKE ALL ON FUNCTION eval.run_audit(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.run_audit(jsonb) TO rail_eval_runner;
RESET ROLE;

-- Bind immutable passage identities to display metadata without opening truth.
SET ROLE data_owner;
CREATE FUNCTION eval.passage_metadata(ids uuid[]) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce(jsonb_agg(to_jsonb(p)||jsonb_build_object('width_pt',pg.width_pt,'height_pt',pg.height_pt,
  'selector',e.selector,'artifact_sha256',e.artifact_sha,'source_id',ds.source_id,'title',coalesce(d.title,ds.title),
  'publisher',coalesce(d.issuer_label,s.publisher_label),'edition_ref',ed.id,'known_from',ed.captured_at,
  'publisher_url',f.requested_uri) ORDER BY p.id),'[]')
 FROM doc.passage p JOIN core.readings_at(statement_timestamp()) r ON r.id=p.reading_id
 JOIN raw.evidence e ON e.id=p.evidence_id
 JOIN doc.document d ON d.id=p.document_id JOIN core.edition ed ON ed.id=d.edition_id
 JOIN core.dataset ds ON ds.id=ed.dataset_id JOIN raw.source s ON s.id=ds.source_id
 LEFT JOIN raw.fetch f ON f.id=ed.first_fetch_id
 LEFT JOIN doc.page pg ON pg.reading_id=p.reading_id AND pg.page_no=p.page_no
 WHERE p.id=ANY(ids) AND ed.captured_at<=statement_timestamp()
$$;
REVOKE ALL ON FUNCTION eval.passage_metadata(uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.passage_metadata(uuid[]) TO rail_record_reader;
RESET ROLE;
