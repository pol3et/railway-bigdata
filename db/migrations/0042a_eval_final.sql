-- EH: immutable experiment receipts, off-by-default final admission.
SET ROLE data_owner;
CREATE FUNCTION eval._validate_freeze(m jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE pin jsonb; truth jsonb; state record; arm jsonb; r jsonb; roles text[];
BEGIN
 IF NOT eval.matches(m,$schema${"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://railway.invalid/contracts/schema/evaluation-freeze.schema.json","title":"EvaluationFreeze","type":"object","properties":{"schema_version":{"type":"string","const":"railway-evaluation-freeze-v1"},"experiment_id":{"type":"string","minLength":1,"maxLength":4000},"commit":{"type":"string","pattern":"^[0-9a-f]{40}$"},"lock_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"contract_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"scorer_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"adapter_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"arms":{"type":"array","items":{"type":"object","properties":{"id":{"type":"string","enum":["lexical","bounded","engine"]},"code_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"prompt_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"config_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"definition_json":{"type":"string","minLength":1,"maxLength":4000}},"required":["id","code_sha256","prompt_sha256","config_sha256","definition_json"],"additionalProperties":false},"minItems":3,"maxItems":3},"model_identity":{"type":"object","properties":{"profile":{"type":"string","const":"course"},"model_id":{"type":"string","minLength":1,"maxLength":4000}},"required":["profile","model_id"],"additionalProperties":false},"qualification_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"corpus_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"retrieval_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"cases":{"type":"array","items":{"type":"object","properties":{"case_id":{"type":"string","minLength":1,"maxLength":4000},"case_version":{"type":"integer","minimum":1},"case_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"group_id":{"type":"string","minLength":1,"maxLength":4000},"set_role":{"type":"string","enum":["development","promotion_check","sealed_final"]},"start_state_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"}},"required":["case_id","case_version","case_sha256","group_id","set_role","start_state_sha256"],"additionalProperties":false},"minItems":1,"maxItems":10000},"start_states":{"type":"object","x-map":true,"additionalProperties":{"type":"object","properties":{"schema_version":{"type":"string","const":"railway-eval-state-v1"},"history":{"type":"array","items":{"type":"string"},"maxItems":1000},"widgets":{"type":"array","items":{"type":"object","properties":{"alias":{"type":"string","minLength":1,"maxLength":4000},"version":{"type":"integer","minimum":1},"state_json":{"type":"string"}},"required":["alias","version","state_json"],"additionalProperties":false},"maxItems":1000},"reset_recipe":{"type":"string","const":"fresh-conversation"}},"required":["schema_version","history","widgets","reset_recipe"],"additionalProperties":false}},"capabilities":{"type":"object","x-map":true,"additionalProperties":{"type":"object","x-map":true,"additionalProperties":{"type":"boolean"}}},"schedule":{"type":"array","items":{"type":"object","properties":{"experiment_id":{"type":"string","minLength":1,"maxLength":4000},"case_id":{"type":"string","minLength":1,"maxLength":4000},"case_version":{"type":"integer","minimum":1},"arm":{"type":"string","enum":["lexical","bounded","engine"]},"repeat":{"type":"integer","minimum":1,"maximum":100}},"required":["experiment_id","case_id","case_version","arm","repeat"],"additionalProperties":false},"minItems":1,"maxItems":30000},"seed":{"type":"integer","minimum":0},"repeats":{"type":"integer","minimum":1,"maximum":100},"limits":{"type":"object","properties":{"deadline_s":{"type":"integer","const":45},"finish_reserve_s":{"type":"integer","const":6},"model_calls":{"type":"integer","const":20},"tool_calls":{"type":"integer","const":16},"output_tokens":{"type":"integer","const":2048},"lexical_calls":{"type":"integer","const":1}},"required":["deadline_s","finish_reserve_s","model_calls","tool_calls","output_tokens","lexical_calls"],"additionalProperties":false},"rubric_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"overlay_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"}},"required":["schema_version","experiment_id","commit","lock_sha256","contract_sha256","scorer_sha256","adapter_sha256","arms","model_identity","qualification_sha256","corpus_sha256","retrieval_sha256","cases","start_states","capabilities","schedule","seed","repeats","limits","rubric_sha256","overlay_sha256"],"additionalProperties":false}$schema$::jsonb) THEN RAISE EXCEPTION 'invalid freeze schema'; END IF;
 IF (SELECT array_agg(x->>'id' ORDER BY x->>'id') FROM jsonb_array_elements(m->'arms') x)<>ARRAY['bounded','engine','lexical'] THEN RAISE EXCEPTION 'three distinct arms required'; END IF;
 IF (SELECT count(DISTINCT x->>'case_id') FROM jsonb_array_elements(m->'cases') x)<>jsonb_array_length(m->'cases') THEN RAISE EXCEPTION 'duplicate cases'; END IF;
 FOR state IN SELECT * FROM jsonb_each(m->'start_states') LOOP
  IF review.digest(state.value)<>state.key THEN RAISE EXCEPTION 'changed starting state'; END IF;
 END LOOP;
 FOR arm IN SELECT * FROM jsonb_array_elements(m->'arms') LOOP
  IF review.digest((arm->>'definition_json')::jsonb)<>arm->>'config_sha256'
   OR (arm->>'definition_json')::jsonb->>'id'<>arm->>'id' THEN RAISE EXCEPTION 'changed arm pins'; END IF;
 END LOOP;
 IF (SELECT count(DISTINCT (x->>'definition_json')::jsonb->'model') FROM jsonb_array_elements(m->'arms') x)<>1 THEN RAISE EXCEPTION 'different models'; END IF;
 IF (SELECT array_agg(key ORDER BY key) FROM jsonb_each(m->'capabilities'))<>ARRAY['bounded','engine','lexical'] THEN RAISE EXCEPTION 'capabilities required'; END IF;
 FOR state IN SELECT * FROM jsonb_each(m->'capabilities') LOOP
  IF (SELECT array_agg(key ORDER BY key) FROM jsonb_each(state.value)) IS DISTINCT FROM
     (SELECT array_agg(x->>'case_id' ORDER BY x->>'case_id') FROM jsonb_array_elements(m->'cases') x)
   OR EXISTS(SELECT FROM jsonb_each(state.value) WHERE jsonb_typeof(value)<>'boolean') THEN RAISE EXCEPTION 'incomplete capabilities'; END IF;
 END LOOP;
 FOR pin IN SELECT * FROM jsonb_array_elements(m->'cases') LOOP
  SELECT payload INTO truth FROM eval.case_pool WHERE case_id=pin->>'case_id' AND case_version=(pin->>'case_version')::integer;
  IF truth IS NULL OR truth->>'human_confirmed'<>'true' OR truth->>'confirmed_by' IS NULL OR truth->>'confirmed_at' IS NULL
   OR review.digest(truth)<>pin->>'case_sha256' OR truth->>'corpus_sha256'<>m->>'corpus_sha256'
   OR truth->>'start_state_sha256'<>pin->>'start_state_sha256' OR NOT (m->'start_states') ? (pin->>'start_state_sha256')
   OR truth->>'group_id'<>pin->>'group_id' OR truth->>'set_role'<>pin->>'set_role' THEN RAISE EXCEPTION 'unknown or changed confirmed case'; END IF;
  IF EXISTS(SELECT FROM eval.case_pool p WHERE p.payload->>'group_id'=truth->>'group_id' AND p.payload->>'set_role'<>truth->>'set_role') THEN RAISE EXCEPTION 'group crosses sets'; END IF;
  IF truth->>'clean_twin_id' IS NOT NULL AND NOT EXISTS(SELECT FROM jsonb_array_elements(m->'cases') x WHERE x->>'case_id'=truth->>'clean_twin_id' AND x->>'group_id'=truth->>'group_id') THEN RAISE EXCEPTION 'missing clean twin'; END IF;
  IF truth->>'set_role'='sealed_final' AND EXISTS(
    SELECT FROM eval.case_exposure e JOIN eval.case_pool p USING(case_id,case_version)
    WHERE (p.payload->>'group_id'=truth->>'group_id' OR e.case_id=truth->>'case_id') AND
     (e.exposed_to_kind IN ('prompt_manifest','proposer_version','few_shot','evaluation_run','aggregate_disclosure')
      OR e.exposed_to_kind='selection' AND e.exposed_to_ref<>m->>'experiment_id')) THEN RAISE EXCEPTION 'final case has prior system exposure or tuning'; END IF;
 END LOOP;
 IF jsonb_array_length(m->'schedule')<>jsonb_array_length(m->'cases')*3*(m->>'repeats')::integer
  OR (SELECT count(DISTINCT x) FROM jsonb_array_elements(m->'schedule') x)<>jsonb_array_length(m->'schedule') THEN RAISE EXCEPTION 'incomplete or duplicate schedule'; END IF;
 FOR r IN SELECT * FROM jsonb_array_elements(m->'schedule') LOOP
  IF r->>'experiment_id'<>m->>'experiment_id' OR (r->>'repeat')::integer>(m->>'repeats')::integer
   OR NOT EXISTS(SELECT FROM jsonb_array_elements(m->'cases') x WHERE x->>'case_id'=r->>'case_id' AND x->'case_version'=r->'case_version') THEN RAISE EXCEPTION 'schedule outside freeze'; END IF;
 END LOOP;
END $$;
REVOKE ALL ON FUNCTION eval._validate_freeze(jsonb) FROM PUBLIC;

CREATE FUNCTION eval.freeze_experiment(c jsonb,m jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE prior ops.admin_action; result jsonb; ident uuid:=gen_random_uuid();
BEGIN
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'freeze requires READ COMMITTED'; END IF;
 PERFORM serve._context(c,false);
 IF NOT EXISTS(SELECT FROM app.user_account WHERE id=(c->>'user_id')::uuid AND platform_role='admin' AND status='active') THEN RAISE EXCEPTION 'active admin actor required'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('eval.experiment:'||(c->>'workspace_id')||':'||(m->>'experiment_id'),0));
 SELECT * INTO prior FROM ops.admin_action WHERE action='eval.freeze' AND target_id=m->>'experiment_id' AND workspace_id=(c->>'workspace_id')::uuid;
 IF FOUND THEN
  IF prior.params IS DISTINCT FROM m THEN RAISE EXCEPTION 'divergent immutable freeze'; END IF;
  RETURN prior.result;
 END IF;
 PERFORM eval._validate_freeze(m);
 result:=jsonb_build_object('experiment_id',m->>'experiment_id','freeze_sha256',review.digest(m),'action_id',ident,'status','frozen');
 INSERT INTO ops.admin_action(id,workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
 VALUES(ident,(c->>'workspace_id')::uuid,(c->>'user_id')::uuid,'eval.freeze','evaluation_experiment',m->>'experiment_id',ident,m,result);
 RETURN result;
END $$;

CREATE FUNCTION eval.activate_final(c jsonb,experiment text,freeze_sha text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE frozen ops.admin_action; prior ops.admin_action; result jsonb; ident uuid:=gen_random_uuid(); pin jsonb;
BEGIN
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'activation requires READ COMMITTED'; END IF;
 PERFORM serve._context(c,false);
 IF NOT EXISTS(SELECT FROM app.user_account WHERE id=(c->>'user_id')::uuid AND platform_role='admin' AND status='active') THEN RAISE EXCEPTION 'active admin actor required'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('eval.experiment:'||(c->>'workspace_id')||':'||experiment,0));
 SELECT * INTO frozen FROM ops.admin_action WHERE action='eval.freeze' AND target_id=experiment AND workspace_id=(c->>'workspace_id')::uuid;
 IF NOT FOUND OR frozen.result->>'freeze_sha256' IS DISTINCT FROM freeze_sha THEN RAISE EXCEPTION 'unknown or changed freeze'; END IF;
 SELECT * INTO prior FROM ops.admin_action WHERE action='eval.activate' AND target_id=experiment AND workspace_id=frozen.workspace_id;
 IF FOUND THEN RETURN prior.result; END IF;
 PERFORM eval._validate_freeze(frozen.params);
 FOR pin IN SELECT * FROM jsonb_array_elements(frozen.params->'cases') LOOP
  PERFORM eval.log_exposure(pin->>'case_id',(pin->>'case_version')::integer,'selection',experiment,
   jsonb_build_object('actor_id',c->>'user_id','config_sha256',freeze_sha,'report_sha256',NULL));
 END LOOP;
 result:=jsonb_build_object('experiment_id',experiment,'freeze_sha256',freeze_sha,'action_id',ident,'status','activated');
 INSERT INTO ops.admin_action(id,workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
 VALUES(ident,frozen.workspace_id,(c->>'user_id')::uuid,'eval.activate','evaluation_experiment',experiment,ident,jsonb_build_object('freeze_sha256',freeze_sha),result);
 RETURN result;
END $$;

CREATE FUNCTION eval.final_receipt(c jsonb,experiment text) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 PERFORM serve._context(c,false);
 SELECT a.result INTO result FROM ops.admin_action a WHERE a.workspace_id=(c->>'workspace_id')::uuid AND a.target_id=experiment
  AND a.action IN ('eval.freeze','eval.activate') ORDER BY (a.action='eval.activate') DESC LIMIT 1;
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION eval.freeze_experiment(jsonb,jsonb),eval.activate_final(jsonb,text,text),eval.final_receipt(jsonb,text) FROM PUBLIC;
GRANT USAGE ON SCHEMA eval TO admin_ops;
GRANT EXECUTE ON FUNCTION eval.freeze_experiment(jsonb,jsonb),eval.activate_final(jsonb,text,text) TO admin_ops;
GRANT EXECUTE ON FUNCTION eval.final_receipt(jsonb,text) TO rail_eval_runner;
CREATE OR REPLACE FUNCTION eval.claim_trial(c jsonb,t jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE truth jsonb; identity text; prior ops.admin_action; result jsonb; k text; frozen ops.admin_action; receipt jsonb;
BEGIN
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'trial admission requires READ COMMITTED'; END IF;
 PERFORM serve._context(c,false);
 PERFORM serve._keys(t,ARRAY['experiment_id','case_id','case_version','arm','repeat','run_id','case_sha256','config_sha256','corpus_sha256','start_state_sha256','freeze_sha256'],
  ARRAY['experiment_id','case_id','case_version','arm','repeat','run_id','case_sha256','config_sha256','corpus_sha256','start_state_sha256']);
 IF nullif(btrim(t->>'experiment_id'),'') IS NULL OR t->>'arm' NOT IN ('engine','lexical','bounded')
 OR (t->>'repeat')!~'^[1-9][0-9]*$' OR (t->>'repeat')::integer>100 OR (t->>'case_version')!~'^[1-9][0-9]*$' THEN
  RAISE EXCEPTION 'invalid trial identity';
 END IF;
 PERFORM (t->>'run_id')::uuid;
 FOREACH k IN ARRAY ARRAY['case_sha256','config_sha256','corpus_sha256','start_state_sha256'] LOOP
  IF t->>k !~ '^[0-9a-f]{64}$' THEN RAISE EXCEPTION 'invalid trial digest'; END IF;
 END LOOP;
 SELECT payload INTO truth FROM eval.case_pool WHERE case_id=t->>'case_id' AND case_version=(t->>'case_version')::integer;
 IF truth IS NULL OR truth->>'human_confirmed'<>'true'
 OR review.digest(truth)<>t->>'case_sha256' OR truth->>'corpus_sha256'<>t->>'corpus_sha256'
 OR truth->>'start_state_sha256'<>t->>'start_state_sha256' THEN RAISE EXCEPTION 'unknown, changed or sealed trial truth'; END IF;
 IF truth->>'set_role'='sealed_final' OR t ? 'freeze_sha256' THEN
  PERFORM pg_advisory_xact_lock(hashtextextended('eval.experiment:'||(c->>'workspace_id')||':'||(t->>'experiment_id'),0));
  receipt:=eval.final_receipt(c,t->>'experiment_id');
  IF receipt IS NULL OR receipt->>'status'<>'activated' OR receipt->>'freeze_sha256' IS DISTINCT FROM t->>'freeze_sha256' THEN RAISE EXCEPTION 'sealed final not activated'; END IF;
  SELECT * INTO frozen FROM ops.admin_action WHERE workspace_id=(c->>'workspace_id')::uuid AND action='eval.freeze' AND target_id=t->>'experiment_id';
  IF NOT EXISTS(SELECT FROM jsonb_array_elements(frozen.params->'schedule') x WHERE x=jsonb_build_object('experiment_id',t->'experiment_id','case_id',t->'case_id','case_version',t->'case_version','arm',t->'arm','repeat',t->'repeat'))
   OR NOT EXISTS(SELECT FROM jsonb_array_elements(frozen.params->'arms') x WHERE x->>'id'=t->>'arm' AND x->>'config_sha256'=t->>'config_sha256')
   OR NOT EXISTS(SELECT FROM jsonb_array_elements(frozen.params->'cases') x WHERE x->>'case_id'=t->>'case_id' AND x->>'case_sha256'=t->>'case_sha256') THEN RAISE EXCEPTION 'trial outside activated freeze'; END IF;
 END IF;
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

RESET ROLE;

SET ROLE data_owner;
ALTER FUNCTION eval.run_audit(jsonb) RENAME TO _run_audit_before_final;
REVOKE ALL ON FUNCTION eval._run_audit_before_final(jsonb) FROM rail_eval_runner;
CREATE FUNCTION eval.run_audit(c jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE tools jsonb; route text;
BEGIN
 PERFORM serve._context(c);
 SELECT coalesce(jsonb_agg(jsonb_build_object('id',id,'seq',seq,'name',tool_name,'arguments',args) ORDER BY seq),'[]') INTO tools
 FROM conv.tool_call WHERE workspace_id=(c->>'workspace_id')::uuid AND agent_run_id=(c->>'agent_run_id')::uuid;
 IF EXISTS(SELECT FROM jsonb_array_elements(tools) x WHERE x->>'name'='request_scope') THEN route:='statistics';
 ELSIF EXISTS(SELECT FROM jsonb_array_elements(tools) x WHERE x->>'name' IN ('step_rescale','step_append','widget_annotate')) THEN route:='widget_edit'; END IF;
 RETURN eval._run_audit_before_final(c)||jsonb_build_object('tools',tools,'route',route);
END $$;
REVOKE ALL ON FUNCTION eval.run_audit(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.run_audit(jsonb) TO rail_eval_runner;
RESET ROLE;
