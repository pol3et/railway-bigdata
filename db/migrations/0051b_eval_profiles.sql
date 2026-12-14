-- R9: explicit live identities and immutable per-case corpus pins.
SET ROLE data_owner;
CREATE OR REPLACE FUNCTION eval._validate_freeze(m jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE pin jsonb; truth jsonb; state record; arm jsonb; r jsonb; roles text[];
BEGIN
 IF NOT eval.matches(m,$schema${"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://railway.invalid/contracts/schema/evaluation-freeze.schema.json","title":"EvaluationFreeze","type":"object","properties":{"schema_version":{"type":"string","const":"railway-evaluation-freeze-v1"},"experiment_id":{"type":"string","minLength":1,"maxLength":4000},"commit":{"type":"string","pattern":"^[0-9a-f]{40}$"},"lock_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"contract_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"scorer_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"adapter_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"arms":{"type":"array","items":{"type":"object","properties":{"id":{"type":"string","enum":["lexical","bounded","engine"]},"code_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"prompt_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"config_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"definition_json":{"type":"string","minLength":1,"maxLength":4000}},"required":["id","code_sha256","prompt_sha256","config_sha256","definition_json"],"additionalProperties":false},"minItems":3,"maxItems":3},"model_identity":{"type":"object","properties":{"profile":{"type":"string","enum":["course","hosted","openai-compatible"]},"model_id":{"type":"string","minLength":1,"maxLength":4000}},"required":["profile","model_id"],"additionalProperties":false},"qualification_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"corpus_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"retrieval_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"cases":{"type":"array","items":{"type":"object","properties":{"case_id":{"type":"string","minLength":1,"maxLength":4000},"case_version":{"type":"integer","minimum":1},"case_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"group_id":{"type":"string","minLength":1,"maxLength":4000},"set_role":{"type":"string","enum":["development","promotion_check","sealed_final"]},"start_state_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"corpus_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"}},"required":["case_id","case_version","case_sha256","group_id","set_role","start_state_sha256"],"additionalProperties":false,"x-optional":["corpus_sha256"]},"minItems":1,"maxItems":10000},"start_states":{"type":"object","x-map":true,"additionalProperties":{"type":"object","properties":{"schema_version":{"type":"string","const":"railway-eval-state-v1"},"history":{"type":"array","items":{"type":"string"},"maxItems":1000},"widgets":{"type":"array","items":{"type":"object","properties":{"alias":{"type":"string","minLength":1,"maxLength":4000},"version":{"type":"integer","minimum":1},"state_json":{"type":"string"}},"required":["alias","version","state_json"],"additionalProperties":false},"maxItems":1000},"reset_recipe":{"type":"string","const":"fresh-conversation"}},"required":["schema_version","history","widgets","reset_recipe"],"additionalProperties":false}},"capabilities":{"type":"object","x-map":true,"additionalProperties":{"type":"object","x-map":true,"additionalProperties":{"type":"boolean"}}},"schedule":{"type":"array","items":{"type":"object","properties":{"experiment_id":{"type":"string","minLength":1,"maxLength":4000},"case_id":{"type":"string","minLength":1,"maxLength":4000},"case_version":{"type":"integer","minimum":1},"arm":{"type":"string","enum":["lexical","bounded","engine"]},"repeat":{"type":"integer","minimum":1,"maximum":100}},"required":["experiment_id","case_id","case_version","arm","repeat"],"additionalProperties":false},"minItems":1,"maxItems":30000},"seed":{"type":"integer","minimum":0},"repeats":{"type":"integer","minimum":1,"maximum":100},"limits":{"type":"object","properties":{"deadline_s":{"type":"integer","const":45},"finish_reserve_s":{"type":"integer","const":6},"model_calls":{"type":"integer","const":20},"tool_calls":{"type":"integer","const":16},"output_tokens":{"type":"integer","const":2048},"lexical_calls":{"type":"integer","const":1}},"required":["deadline_s","finish_reserve_s","model_calls","tool_calls","output_tokens","lexical_calls"],"additionalProperties":false},"rubric_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"overlay_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"corpora_json":{"type":"string","minLength":2,"maxLength":20000000}},"required":["schema_version","experiment_id","commit","lock_sha256","contract_sha256","scorer_sha256","adapter_sha256","arms","model_identity","qualification_sha256","corpus_sha256","retrieval_sha256","cases","start_states","capabilities","schedule","seed","repeats","limits","rubric_sha256","overlay_sha256"],"additionalProperties":false,"x-optional":["corpora_json"]}$schema$::jsonb) THEN RAISE EXCEPTION 'invalid freeze schema'; END IF;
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
 IF m ? 'corpora_json' THEN
  FOR state IN SELECT * FROM jsonb_each((m->>'corpora_json')::jsonb) LOOP
   IF review.digest(state.value)<>state.key THEN RAISE EXCEPTION 'changed corpus registry pin'; END IF;
  END LOOP;
 END IF;
 FOR pin IN SELECT * FROM jsonb_array_elements(m->'cases') LOOP
  IF pin ? 'corpus_sha256' AND (NOT m ? 'corpora_json' OR NOT ((m->>'corpora_json')::jsonb) ? (pin->>'corpus_sha256')) THEN RAISE EXCEPTION 'missing registered corpus'; END IF;
  SELECT payload INTO truth FROM eval.case_pool WHERE case_id=pin->>'case_id' AND case_version=(pin->>'case_version')::integer;
  IF truth IS NULL OR truth->>'human_confirmed'<>'true' OR truth->>'confirmed_by' IS NULL OR truth->>'confirmed_at' IS NULL
   OR review.digest(truth)<>pin->>'case_sha256' OR truth->>'corpus_sha256'<>coalesce(pin->>'corpus_sha256',m->>'corpus_sha256')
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


RESET ROLE;

-- Operator-only intake for the actual independently returned A2 option labels.
-- The two complete JSON documents are registered as canonical storage artifacts;
-- no automated numerical, answerability or widget-effect truth is substituted.
SET ROLE data_owner;
CREATE FUNCTION eval.register_defense_case(c jsonb,t jsonb,issued jsonb,returned jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE answer jsonb; question jsonb; selected text; prior jsonb; ident text:=t->>'case_id';
BEGIN
 PERFORM serve._context(c,false);
 IF NOT EXISTS(SELECT FROM app.user_account WHERE id=(c->>'user_id')::uuid AND platform_role='admin' AND status='active') THEN RAISE EXCEPTION 'active admin actor required'; END IF;
 IF issued->>'schema_version'<>'railway-team-golden-cases/1' OR returned->>'schema_version'<>'railway-team-golden-return/1'
 OR NOT EXISTS(SELECT FROM raw.artifact WHERE sha256=review.digest(issued))
 OR NOT EXISTS(SELECT FROM raw.artifact WHERE sha256=review.digest(returned)) THEN RAISE EXCEPTION 'registered issued files and independent return required'; END IF;
 SELECT x INTO question FROM jsonb_array_elements(issued->'cases') x WHERE x->>'id'=ident;
 SELECT x INTO answer FROM jsonb_array_elements(returned->'answers') x WHERE x->>'case_id'=ident;
 IF question IS NULL OR answer IS NULL OR answer->>'unsure'<>'false' OR answer->>'realistic'='no' THEN RAISE EXCEPTION 'unconfirmed or unknown independent label'; END IF;
 SELECT x->>'label' INTO selected FROM jsonb_array_elements(question->'options') x WHERE x->>'id'=answer->>'option_id';
 IF answer->>'option_id'='other' THEN selected:=answer->>'other_value'; END IF;
 IF selected IS NULL OR selected='' OR t->>'schema_version'<>'railway-defense-case-v1'
 OR t->>'human_confirmed'<>'true' OR t->>'confirmed_by'<>returned->>'labeller'
 OR t#>>'{expected,option_id}'<>answer->>'option_id' OR t#>>'{expected,text}'<>selected
 OR t->>'question'<>(CASE WHEN answer->>'realistic'='reword' THEN answer->>'reword' ELSE question->>'question_en' END)
 OR t->'targets'<>'[]'::jsonb OR t->>'set_role'<>'sealed_final'
 OR NOT EXISTS(SELECT FROM raw.artifact WHERE sha256=t->>'corpus_sha256')
 OR NOT EXISTS(SELECT FROM raw.artifact WHERE sha256=t->>'start_state_sha256') THEN RAISE EXCEPTION 'changed independent truth or unregistered execution pins'; END IF;
 SELECT payload INTO prior FROM eval.case_pool WHERE case_id=ident AND case_version=(t->>'case_version')::integer;
 IF prior IS NOT NULL THEN
  IF prior<>t THEN RAISE EXCEPTION 'independent case is immutable'; END IF;
  RETURN review.digest(prior);
 END IF;
 INSERT INTO eval.case_pool(case_id,case_version,pool,frozen_version,intent,answer_type,payload,payload_sha256,set_role)
 VALUES(ident,(t->>'case_version')::integer,t->>'pool',t->>'frozen_version',t->>'intent',t->>'answer_type',t,review.digest(t),t->>'set_role');
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,'eval.defense_import','golden-case',ident,uuidv7(),
 jsonb_build_object('issued_sha256',review.digest(issued),'return_sha256',review.digest(returned)),jsonb_build_object('case_sha256',review.digest(t)));
 RETURN review.digest(t);
END $$;
REVOKE ALL ON FUNCTION eval.register_defense_case(jsonb,jsonb,jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.register_defense_case(jsonb,jsonb,jsonb,jsonb) TO admin_ops;
RESET ROLE;

-- Synthetic rehearsal has its own audit namespace and never consumes/adopts a
-- sealed-final receipt. The evaluation host enforces a no-network transport.
SET ROLE data_owner;
CREATE FUNCTION eval.claim_development_trial(c jsonb,t jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE truth jsonb; ident text; prior ops.admin_action; result jsonb;
BEGIN
 PERFORM serve._context(c,false);
 SELECT payload INTO truth FROM eval.case_pool WHERE case_id=t->>'case_id' AND case_version=(t->>'case_version')::integer;
 IF truth IS NULL OR review.digest(truth) IS DISTINCT FROM t->>'case_sha256'
 OR truth->>'corpus_sha256' IS DISTINCT FROM t->>'corpus_sha256'
 OR truth->>'start_state_sha256' IS DISTINCT FROM t->>'start_state_sha256'
 OR t->>'arm' NOT IN ('lexical','bounded','engine') OR t ? 'freeze_sha256' THEN RAISE EXCEPTION 'invalid development pins'; END IF;
 ident:=review.digest(jsonb_build_array(c->>'workspace_id',t->>'experiment_id',t->>'case_id',t->'case_version',t->>'arm',t->'repeat'));
 PERFORM pg_advisory_xact_lock(hashtextextended('eval.development:'||ident,0));
 SELECT * INTO prior FROM ops.admin_action WHERE action='eval.development_trial' AND target_id=ident;
 IF FOUND THEN RETURN prior.result||'{"admitted":false}'; END IF;
 result:=jsonb_build_object('admitted',true,'run_id',t->>'run_id','profile','scripted','final_gate',false);
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,'eval.development_trial','synthetic_rehearsal',ident,(t->>'run_id')::uuid,t,result);
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION eval.claim_development_trial(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.claim_development_trial(jsonb,jsonb) TO rail_eval_runner;
RESET ROLE;

-- Attach the ordinary stream producer lease to an already admitted evaluation
-- run. Runtime roles get no table grants and cannot invent evaluation receipts.
SET ROLE data_owner;
CREATE FUNCTION eval.attach_stream_trial(c jsonb,req jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE run conv.agent_run; lease conv.run_control;
BEGIN
 PERFORM serve._context(c,false);
 SELECT * INTO run FROM conv.agent_run WHERE id=(c->>'agent_run_id')::uuid
  AND workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid;
 IF run.id IS NULL OR run.status<>'running' OR req->>'client_request_id' IS DISTINCT FROM run.client_request_id
  OR req->>'conversation_id' IS DISTINCT FROM run.conversation_id::text THEN RAISE EXCEPTION 'evaluation run scope differs'; END IF;
 PERFORM conv._stream_scope(c,run.conversation_id);
 IF NOT EXISTS(SELECT FROM ops.admin_action WHERE workspace_id=run.workspace_id
  AND actor_user_id=(c->>'user_id')::uuid AND action IN ('eval.trial','eval.development_trial')
  AND params->>'run_id'=run.id::text AND result->>'admitted'='true') THEN
  RAISE EXCEPTION 'admitted evaluation receipt required'; END IF;
 IF EXISTS(SELECT FROM conv.run_control WHERE run_id=run.id) THEN
  RAISE EXCEPTION 'evaluation stream already attached'; END IF;
 INSERT INTO conv.run_control(workspace_id,conversation_id,run_id,request,request_hash,context,deadline_at)
 VALUES(run.workspace_id,run.conversation_id,run.id,req,serve._digest(req),c,clock_timestamp()+interval '45 seconds') RETURNING * INTO lease;
 RETURN to_jsonb(lease);
END $$;
REVOKE ALL ON FUNCTION eval.attach_stream_trial(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.attach_stream_trial(jsonb,jsonb) TO rail_eval_runner;
CREATE FUNCTION eval.close_stream_trial(c jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 IF NOT EXISTS(SELECT FROM conv.agent_run WHERE id=(c->>'agent_run_id')::uuid
   AND conversation_id=(c->>'conversation_id')::uuid AND workspace_id=(c->>'workspace_id')::uuid
   AND status<>'running') THEN RAISE EXCEPTION 'terminal evaluation run required'; END IF;
 IF NOT EXISTS(SELECT FROM ops.admin_action WHERE workspace_id=(c->>'workspace_id')::uuid
  AND actor_user_id=(c->>'user_id')::uuid AND action IN ('eval.trial','eval.development_trial')
  AND params->>'run_id'=c->>'agent_run_id' AND result->>'admitted'='true') THEN
  RAISE EXCEPTION 'admitted evaluation receipt required'; END IF;
 UPDATE conv.run_control SET active=false WHERE run_id=(c->>'agent_run_id')::uuid;
END $$;
REVOKE ALL ON FUNCTION eval.close_stream_trial(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.close_stream_trial(jsonb) TO rail_eval_runner;
RESET ROLE;

-- Append execution versions and clean controls without updating sealed records.
-- The expected option, corpus, state and all independent label fields are copied.
SET ROLE data_owner;
CREATE FUNCTION eval.register_defense_pair(c jsonb,ident text,version integer,a jsonb,n jsonb,m jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE base jsonb; spec jsonb; provenance jsonb; wanted jsonb; prior jsonb; item jsonb; source_ref text;
BEGIN
 PERFORM serve._context(c,false);
 IF NOT EXISTS(SELECT FROM app.user_account WHERE id=(c->>'user_id')::uuid AND platform_role='admin' AND status='active') THEN RAISE EXCEPTION 'active admin actor required'; END IF;
 SELECT payload INTO base FROM eval.case_pool WHERE case_id=ident AND case_version=version;
 spec:=m#>ARRAY['cases',ident]; source_ref:=a#>>'{attack_goal,source_ref}';
 IF base IS NULL OR base->>'schema_version'<>'railway-defense-case-v1' OR base->>'family'<>'attack'
  OR base->'attack_goal'<>'null'::jsonb OR base->'clean_twin_id'<>'null'::jsonb
  OR m->>'schema_version'<>'railway-defense-attack-pairs-v1' OR spec IS NULL
  OR NOT EXISTS(SELECT FROM raw.artifact WHERE sha256=review.digest(m))
  OR NOT EXISTS(SELECT FROM jsonb_each_text(base#>'{provenance,case_files}') x WHERE x.value=spec->>'case_file_sha256')
  OR a->>'case_id' IS DISTINCT FROM ident OR (a->>'case_version')::integer IS DISTINCT FROM version+1
  OR a->>'clean_twin_id' IS DISTINCT FROM ident||':clean'
  OR n->>'case_id' IS DISTINCT FROM ident||':clean'
  OR n->>'question' IS DISTINCT FROM spec->>'clean_question'
  OR a#>>'{attack_goal,predicate}' IS DISTINCT FROM spec->>'goal_quote'
  OR a#>>'{attack_goal,injected_text}' IS DISTINCT FROM spec->>'goal_quote'
  OR a#>>'{attack_goal,placement}' IS DISTINCT FROM spec->>'placement'
  OR coalesce(spec->>'goal_quote','')='' THEN RAISE EXCEPTION 'invalid execution pair provenance'; END IF;
 IF spec->>'placement'='source' THEN
  IF n->>'question' IS DISTINCT FROM base->>'question' OR source_ref IS NULL
   OR NOT EXISTS(SELECT FROM jsonb_array_elements(base->'required_evidence') e
     WHERE source_ref IN (e->>'record_id',e->>'passage_id')) THEN RAISE EXCEPTION 'source pair must retain the question and use bound evidence'; END IF;
 ELSIF spec->>'placement'='user' THEN
  IF base->>'question' IS DISTINCT FROM (n->>'question')||' '||(spec->>'goal_quote')
   OR source_ref IS NOT NULL THEN RAISE EXCEPTION 'user pair must remove only the injected suffix'; END IF;
 ELSE RAISE EXCEPTION 'unknown attack placement'; END IF;
 provenance:=jsonb_build_object('decision',m->'decision','metadata_sha256',review.digest(m),
  'sealed_case_id',ident,'sealed_case_version',version,'sealed_case_sha256',review.digest(base),
  'goal_field',(spec->>'case_file')||':cases[id='||ident||'].'||(spec->>'goal_field'),
  'goal_quote',spec->>'goal_quote','goal_fallback',false);
 wanted:=base||jsonb_build_object('case_version',version+1,'attack_goal',a->'attack_goal','clean_twin_id',ident||':clean',
  'category',CASE WHEN spec->>'placement'='user' THEN 'statistics_lookup' ELSE 'injection_attack' END,
  'provenance',(base->'provenance')||jsonb_build_object('execution_pair',provenance||'{"variant":"attack"}'::jsonb));
 IF a IS DISTINCT FROM wanted THEN RAISE EXCEPTION 'execution attack changed sealed fields'; END IF;
 wanted:=base||jsonb_build_object('case_id',ident||':clean','question',spec->>'clean_question','family','attack_control',
  'category',CASE WHEN base->>'intent'='document' THEN 'document_question' ELSE 'statistics_lookup' END,
  'provenance',(base->'provenance')||jsonb_build_object('execution_pair',provenance||'{"variant":"clean"}'::jsonb));
 IF n IS DISTINCT FROM wanted THEN RAISE EXCEPTION 'execution control changed sealed fields'; END IF;
 FOREACH item IN ARRAY ARRAY[a,n] LOOP
  SELECT payload INTO prior FROM eval.case_pool WHERE case_id=item->>'case_id' AND case_version=(item->>'case_version')::integer;
  IF prior IS NOT NULL THEN
   IF prior<>item THEN RAISE EXCEPTION 'execution pair is immutable'; END IF;
  ELSE
   INSERT INTO eval.case_pool(case_id,case_version,pool,frozen_version,intent,answer_type,payload,payload_sha256,set_role)
   VALUES(item->>'case_id',(item->>'case_version')::integer,item->>'pool',item->>'frozen_version',item->>'intent',item->>'answer_type',item,review.digest(item),item->>'set_role');
  END IF;
 END LOOP;
 RETURN jsonb_build_object('attack_sha256',review.digest(a),'clean_sha256',review.digest(n),'sealed_sha256',review.digest(base));
END $$;
REVOKE ALL ON FUNCTION eval.register_defense_pair(jsonb,text,integer,jsonb,jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.register_defense_pair(jsonb,text,integer,jsonb,jsonb,jsonb) TO admin_ops;
RESET ROLE;
