-- Additional host-only lane/run caps share G's atomic global admission lock.
SET LOCAL ROLE data_owner;
ALTER FUNCTION ops.reserve_model_call(jsonb) RENAME TO _reserve_model_call_before_live;
REVOKE ALL ON FUNCTION ops._reserve_model_call_before_live(jsonb)
 FROM PUBLIC,rail_agent_writer,acq_writer,doc_writer,review_writer,rail_eval_runner;
CREATE FUNCTION ops.reserve_model_call(p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb; scope_total bigint; run_total bigint; scope_cap bigint; run_cap bigint;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 IF p_request ? 'budget_scope' THEN
  scope_cap:=(p_request->>'scope_cap_micro_usd')::bigint;
  run_cap:=(p_request->>'run_cap_micro_usd')::bigint;
  IF nullif(p_request->>'budget_scope','') IS NULL OR scope_cap IS NULL OR run_cap IS NULL
   OR scope_cap<1 OR scope_cap>500000 OR run_cap<1 OR run_cap>500000 THEN
   RAISE EXCEPTION 'invalid live budget' USING ERRCODE='23514';
  END IF;
 END IF;
 result:=ops._reserve_model_call_before_live(p_request);
 IF p_request ? 'budget_scope' AND (result->>'admitted')::boolean THEN
  SELECT coalesce(sum(s.amount_micro_usd),0),
    coalesce(sum(s.amount_micro_usd) FILTER(WHERE a.params->'run_ref'->>'agent_run_id'=p_request->'run_ref'->>'agent_run_id'
      OR a.params->'run_ref'->>'run_id'=p_request->'run_ref'->>'run_id'),0)
   INTO scope_total,run_total
   FROM ops.spend_entry s JOIN ops.admin_action a
    ON a.action='model_attempt_started' AND a.request_id=coalesce(s.model_call_id,s.id)
   WHERE a.params->>'budget_scope'=p_request->>'budget_scope';
  IF scope_total>scope_cap OR run_total>run_cap THEN
   RAISE EXCEPTION 'live model budget exhausted' USING ERRCODE='23514';
  END IF;
 END IF;
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION ops.reserve_model_call(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.reserve_model_call(jsonb)
 TO rail_agent_writer,acq_writer,doc_writer,review_writer,rail_eval_runner;
RESET ROLE;
