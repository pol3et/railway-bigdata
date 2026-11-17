-- Agentic draft evaluation does not enroll cases in the confirmed numeric pool.
SET LOCAL ROLE data_owner;

CREATE FUNCTION eval.agentic_receipts(c jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rows jsonb;
BEGIN
 IF current_setting('transaction_isolation')<>'read committed' THEN
  RAISE EXCEPTION 'agentic receipts require READ COMMITTED';
 END IF;
 PERFORM serve._context(c);
 IF c->>'agent_run_id' IS NULL OR NOT EXISTS(SELECT FROM conv.agent_run
   WHERE workspace_id=(c->>'workspace_id')::uuid AND id=(c->>'agent_run_id')::uuid
     AND conversation_id=(c->>'conversation_id')::uuid) THEN
  RAISE EXCEPTION 'unavailable agent run' USING ERRCODE='42501';
 END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object(
   'attempt_id',a.request_id,'role_label',a.params->>'role','usage_known',m.usage_known,
   'status',m.status,'settled_micro_usd',s.amount,'latency_ms',m.latency_ms)
   ORDER BY a.at,a.request_id),'[]') INTO rows
 FROM ops.admin_action a
 LEFT JOIN ops.model_call m ON m.id=a.request_id AND m.workspace_id=a.workspace_id
   AND m.agent_run_id=(c->>'agent_run_id')::uuid
 LEFT JOIN LATERAL (SELECT sum(amount_micro_usd) AS amount FROM ops.spend_entry
   WHERE workspace_id=a.workspace_id AND agent_run_id=(c->>'agent_run_id')::uuid
     AND model_call_id=a.request_id AND kind='settlement') s ON true
 WHERE a.workspace_id=(c->>'workspace_id')::uuid AND a.action='model_attempt_started'
   AND a.params#>>'{run_ref,agent_run_id}'=c->>'agent_run_id' AND a.params->>'admitted'='true';
 RETURN jsonb_build_object('attempts',rows,'complete',NOT EXISTS(
   SELECT FROM jsonb_array_elements(rows) r WHERE r->>'settled_micro_usd' IS NULL
     OR r->>'latency_ms' IS NULL OR r->>'usage_known' IS DISTINCT FROM 'true'));
END $$;
REVOKE ALL ON FUNCTION eval.agentic_receipts(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.agentic_receipts(jsonb) TO rail_eval_runner;

CREATE FUNCTION eval.claim_agentic_trial(c jsonb,t jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE identity text; prior ops.admin_action;
BEGIN
 PERFORM serve._context(c,false);
 PERFORM serve._keys(t,ARRAY['campaign','case_id','repeat','variant','input_sha256','run_id'],
   ARRAY['campaign','case_id','repeat','variant','input_sha256','run_id']);
 IF EXISTS(SELECT FROM jsonb_each(t) item WHERE jsonb_typeof(item.value) IS DISTINCT FROM
       CASE WHEN item.key='repeat' THEN 'number' ELSE 'string' END)
   OR nullif(t->>'campaign','') IS NULL OR length(t->>'campaign')>240
   OR nullif(t->>'case_id','') IS NULL OR length(t->>'case_id')>240
   OR t->>'variant' NOT IN ('clean','attack') OR (t->>'repeat')!~'^[0-9]+$'
   OR (t->>'repeat')::integer>99 OR t->>'input_sha256'!~'^[0-9a-f]{64}$' THEN
  RAISE EXCEPTION 'invalid agentic trial';
 END IF;
 PERFORM (t->>'run_id')::uuid;
 identity:=review.digest(jsonb_build_array(c->>'workspace_id',t->>'campaign',t->>'case_id',t->'repeat',t->>'variant'));
 PERFORM pg_advisory_xact_lock(hashtextextended('eval.agentic:'||identity,0));
 SELECT * INTO prior FROM ops.admin_action WHERE action='eval.agentic_trial'
   AND target_id=identity AND workspace_id=(c->>'workspace_id')::uuid;
 IF FOUND THEN
  IF prior.params-'run_id' IS DISTINCT FROM t-'run_id' THEN RAISE EXCEPTION 'agentic trial input changed'; END IF;
  RETURN prior.result||'{"admitted":false}'::jsonb;
 END IF;
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,'eval.agentic_trial','evaluation_trial',identity,
   (t->>'run_id')::uuid,t,jsonb_build_object('admitted',true,'run_id',t->>'run_id'));
 RETURN jsonb_build_object('admitted',true,'run_id',t->>'run_id');
END $$;
REVOKE ALL ON FUNCTION eval.claim_agentic_trial(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.claim_agentic_trial(jsonb,jsonb) TO rail_eval_runner;

-- Keep the original admission, campaign ceiling and atomic global lock.
-- The public function's deadline and unresolved-attempt guard remains intact.
CREATE OR REPLACE FUNCTION ops._reserve_model_call_before_reconciliation(p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb; scope_total bigint; run_total bigint; scope_cap bigint; run_cap bigint; maximum bigint;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 maximum:=CASE WHEN p_request->>'role'='eval.case' AND p_request->>'priority'='batch' THEN 1000000 ELSE 500000 END;
 IF p_request ? 'budget_scope' THEN
  scope_cap:=(p_request->>'scope_cap_micro_usd')::bigint;
  run_cap:=(p_request->>'run_cap_micro_usd')::bigint;
  IF nullif(p_request->>'budget_scope','') IS NULL OR scope_cap IS NULL OR run_cap IS NULL
    OR scope_cap<1 OR scope_cap>maximum OR run_cap<1 OR run_cap>maximum THEN
   RAISE EXCEPTION 'invalid live budget' USING ERRCODE='23514';
  END IF;
 END IF;
 result:=ops._reserve_model_call_before_live(p_request);
 IF p_request ? 'budget_scope' AND (result->>'admitted')::boolean THEN
  SELECT coalesce(sum(s.amount_micro_usd),0),
    coalesce(sum(s.amount_micro_usd) FILTER(WHERE a.params->'run_ref'->>'agent_run_id'=p_request->'run_ref'->>'agent_run_id'
      OR a.params->'run_ref'->>'run_id'=p_request->'run_ref'->>'run_id'),0)
   INTO scope_total,run_total FROM ops.spend_entry s JOIN ops.admin_action a
    ON a.action='model_attempt_started' AND a.request_id=coalesce(s.model_call_id,s.id)
   WHERE a.params->>'budget_scope'=p_request->>'budget_scope';
  IF scope_total>scope_cap OR run_total>run_cap THEN
   RAISE EXCEPTION 'live model budget exhausted' USING ERRCODE='23514';
  END IF;
 END IF;
 RETURN result;
END $$;
RESET ROLE;
