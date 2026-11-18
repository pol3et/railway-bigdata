-- Bound unknown model liabilities without discarding immutable usage evidence.
SET LOCAL ROLE data_owner;

ALTER TABLE ops.spend_entry ADD COLUMN settlement_basis text NOT NULL DEFAULT 'provider'
 CHECK (settlement_basis IN ('provider','estimated'));
COMMENT ON COLUMN ops.spend_entry.settlement_basis IS
 'For settlements/adjustments: provider usage or conservative reserved upper bound. Reservations/releases are not usage.';

CREATE FUNCTION ops._model_usage_cost(p_result jsonb,p_rate uuid) RETURNS bigint
LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
DECLARE u jsonb:=p_result->'usage'; rate ops.rate_card;
BEGIN
 IF ops._completion_valid(p_result) IS NOT TRUE OR u->>'input' IS NULL OR u->>'cached' IS NULL
 OR u->>'cache_write' IS NULL OR u->>'output' IS NULL THEN RETURN NULL; END IF;
 IF (u->>'cached')::numeric+(u->>'cache_write')::numeric>(u->>'input')::numeric THEN RETURN NULL; END IF;
 SELECT * INTO STRICT rate FROM ops.rate_card WHERE id=p_rate;
 RETURN ceil((((u->>'input')::numeric-(u->>'cached')::numeric-(u->>'cache_write')::numeric)*rate.input_micro_usd_per_million
  +(u->>'cached')::numeric*rate.cached_micro_usd_per_million
  +(u->>'cache_write')::numeric*rate.cache_write_micro_usd_per_million
  +(u->>'output')::numeric*rate.output_micro_usd_per_million)/1000000)::bigint;
END $$;

CREATE FUNCTION ops._settle_model_liability(p_attempt uuid,p_result jsonb,p_basis text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE a ops.admin_action; reservation ops.spend_entry; rate ops.rate_card;
 cost bigint; previous bigint; outcome jsonb; basis text; reported bigint;
 input_max numeric; output_max numeric;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 SELECT * INTO STRICT a FROM ops.admin_action WHERE action='model_attempt_started' AND request_id=p_attempt;
 SELECT * INTO STRICT reservation FROM ops.spend_entry WHERE id=p_attempt AND kind='reservation';
 SELECT * INTO STRICT rate FROM ops.rate_card WHERE id=reservation.rate_card_id;
 IF p_basis='provider' THEN
  cost:=ops._model_usage_cost(p_result,rate.id);
  IF cost IS NULL THEN RAISE EXCEPTION 'Complete usage required' USING ERRCODE='22023'; END IF;
  -- A subsequent contradictory receipt cannot reduce already reported usage.
  SELECT max((result->>'settled')::bigint) INTO reported FROM ops.admin_action
   WHERE action='model_liability_settled' AND target_id=p_attempt::text AND params->>'basis'='provider';
  cost:=greatest(cost,reported);
 ELSIF p_basis='estimated' THEN
  cost:=reservation.amount_micro_usd;
  -- Partial provider usage is also evidence: never estimate below its possible charge.
  SELECT max(greatest((r->'usage'->>'input')::numeric,
    coalesce((r->'usage'->>'cached')::numeric,0)+coalesce((r->'usage'->>'cache_write')::numeric,0))),
    max((r->'usage'->>'output')::numeric) INTO input_max,output_max
  FROM (
   SELECT p_result AS r UNION ALL
   SELECT CASE WHEN action='model_attempt_finished' THEN params ELSE params->'completion' END
    FROM ops.admin_action WHERE target_id=p_attempt::text AND workspace_id=a.workspace_id
    AND action IN ('model_attempt_finished','model_completion_staged','model_receipt_intake','model_accounting_receipt')
  ) receipts WHERE ops._completion_valid(r) IS TRUE;
   cost:=greatest(cost,ceil((greatest((a.params->>'input_bound')::numeric,input_max)
      *greatest(rate.input_micro_usd_per_million,rate.cached_micro_usd_per_million,rate.cache_write_micro_usd_per_million)
      +greatest((a.params->>'max_output_tokens')::numeric,output_max)*rate.output_micro_usd_per_million)/1000000)::bigint);
 ELSE RAISE EXCEPTION 'Invalid settlement basis' USING ERRCODE='22023'; END IF;
 SELECT sum(amount_micro_usd) INTO previous FROM ops.spend_entry
  WHERE model_call_id=p_attempt AND kind IN ('settlement','adjustment');
 SELECT params->>'basis' INTO basis FROM ops.admin_action WHERE action='model_liability_settled'
  AND target_id=p_attempt::text ORDER BY at DESC,id DESC LIMIT 1;
 IF previous IS NOT NULL AND (
  (p_basis='estimated' AND (coalesce(basis,'provider')='provider' OR previous>=cost))
  OR (p_basis='provider' AND coalesce(basis,'provider')='provider' AND previous>=cost)) THEN
  RETURN jsonb_build_object('attempt_id',p_attempt,'state','settled','settled',previous,'changed',false);
 END IF;
 IF NOT EXISTS(SELECT FROM ops.model_call WHERE id=p_attempt) THEN
  -- Keep unknown usage unknown. The money basis belongs to the ledger/audit,
  -- never fabricated token counts or a fabricated provider response artifact.
  PERFORM ops._record_model_call_before_reconciliation(p_attempt,jsonb_build_object(
   'status','timeout','usage',null,'latency_ms',null,'ttft_ms',null,'provider_request_id',null,'response_artifact_sha',null));
 END IF;
 IF previous IS NULL THEN
  INSERT INTO ops.spend_entry(workspace_id,kind,allowance,role_label,amount_micro_usd,rate_card_id,
   model_call_id,agent_run_id,run_id,reverses_entry_id,settlement_basis)
  VALUES(reservation.workspace_id,'settlement',reservation.allowance,reservation.role_label,cost,rate.id,
   p_attempt,reservation.agent_run_id,reservation.run_id,null,p_basis),
   (reservation.workspace_id,'release',reservation.allowance,reservation.role_label,-reservation.amount_micro_usd,rate.id,
   p_attempt,reservation.agent_run_id,reservation.run_id,reservation.id,p_basis);
 ELSE
  INSERT INTO ops.spend_entry(workspace_id,kind,allowance,role_label,amount_micro_usd,rate_card_id,
   model_call_id,agent_run_id,run_id,settlement_basis)
  VALUES(reservation.workspace_id,'adjustment',reservation.allowance,reservation.role_label,cost-previous,rate.id,
   p_attempt,reservation.agent_run_id,reservation.run_id,p_basis);
 END IF;
 outcome:=jsonb_build_object('attempt_id',p_attempt,'state','settled','settled',cost,'changed',true);
 INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result,at)
 VALUES(a.workspace_id,'model_liability_settled','model_call',p_attempt::text,uuidv7(),
  jsonb_build_object('basis',p_basis,'completion',p_result),outcome,clock_timestamp());
 PERFORM ops.model_log_state(a.workspace_id);
 RETURN outcome;
END $$;

-- A narrowly scoped accounting path survives cancellation of the generation.
-- No answer publication or further provider calls are authorized by a receipt.
CREATE FUNCTION ops.record_model_accounting_receipt(p_attempt uuid,p_result jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE a ops.admin_action; sha text; outcome jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 SELECT * INTO a FROM ops.admin_action WHERE action='model_attempt_started' AND request_id=p_attempt;
 IF a.id IS NULL OR a.params->>'admitted' IS DISTINCT FROM 'true' OR ops._completion_valid(p_result) IS NOT TRUE
 OR nullif(p_result->>'provider_request_id','') IS NULL THEN
  RAISE EXCEPTION 'Invalid accounting receipt' USING ERRCODE='22023'; END IF;
 IF a.params->>'deadline_at' IS NULL OR clock_timestamp()>(a.params->>'deadline_at')::timestamptz+interval '5 minutes' THEN
  RAISE EXCEPTION 'Accounting receipt window ended' USING ERRCODE='55000'; END IF;
 IF EXISTS(SELECT FROM ops.admin_action r WHERE r.action IN ('model_completion_staged','model_receipt_intake','model_accounting_receipt')
  AND r.params->>'provider'=a.params->>'provider'
  AND r.params->'completion'->>'provider_request_id'=p_result->>'provider_request_id'
  AND r.target_id<>p_attempt::text) THEN
  RAISE EXCEPTION 'Provider receipt belongs to another attempt' USING ERRCODE='22023'; END IF;
 sha:=encode(sha256(convert_to(jsonb_build_array(p_attempt,a.params->>'provider',p_result)::text,'UTF8')),'hex');
 IF NOT EXISTS(SELECT FROM ops.admin_action WHERE action='model_accounting_receipt' AND target_id=p_attempt::text
  AND params->>'receipt_sha'=sha) THEN
  INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result,at)
  VALUES(a.workspace_id,'model_accounting_receipt','model_call',p_attempt::text,uuidv7(),
   jsonb_build_object('provider',a.params->>'provider','receipt_sha',sha,'completion',p_result),
   jsonb_build_object('attempt_id',p_attempt,'receipt_sha',sha),clock_timestamp());
 END IF;
 IF ops._model_usage_cost(p_result,(SELECT rate_card_id FROM ops.spend_entry WHERE id=p_attempt)) IS NOT NULL THEN
  RETURN ops._settle_model_liability(p_attempt,p_result,'provider');
 END IF;
 RETURN jsonb_build_object('attempt_id',p_attempt,'state','unresolved','settled',null);
END $$;

CREATE FUNCTION ops.reap_model_reservations() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE item record; receipt jsonb; outcome jsonb; count integer:=0;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 FOR item IN
  SELECT a.*,s.rate_card_id,
   coalesce((a.params->>'deadline_at')::timestamptz,
    CASE WHEN ar.status<>'running' THEN coalesce(ar.finished_at,a.at+interval '45 seconds') END,
    CASE WHEN jr.status IN ('succeeded','failed','cancelled') THEN coalesce(jr.finished_at,a.at+interval '45 seconds') END) AS ended
  FROM ops.admin_action a JOIN ops.spend_entry s ON s.id=a.request_id AND s.kind='reservation'
  LEFT JOIN conv.agent_run ar ON ar.id=(a.params#>>'{run_ref,agent_run_id}')::uuid
  LEFT JOIN ops.run jr ON jr.id=(a.params#>>'{run_ref,run_id}')::uuid
  WHERE a.action='model_attempt_started' AND a.params->>'admitted'='true'
  AND (NOT EXISTS(SELECT FROM ops.spend_entry r WHERE r.reverses_entry_id=s.id AND r.kind='release')
       OR EXISTS(SELECT FROM ops.spend_entry e WHERE e.model_call_id=s.id AND e.kind='settlement' AND e.settlement_basis='estimated'))
  ORDER BY a.at,a.id
 LOOP
  IF item.ended IS NULL OR item.ended>clock_timestamp() THEN CONTINUE; END IF;
  -- Prefer the greatest complete reported cost, not the latest incomplete receipt.
  SELECT r.params->'completion' INTO receipt FROM ops.admin_action r
   WHERE r.action IN ('model_completion_staged','model_receipt_intake','model_accounting_receipt')
   AND r.workspace_id=item.workspace_id AND r.target_id=item.request_id::text
   AND r.params->>'provider'=item.params->>'provider'
   AND (nullif(r.params->'completion'->>'provider_request_id','') IS NOT NULL
        OR EXISTS(SELECT FROM raw.artifact WHERE sha256=r.params->'completion'->>'response_artifact_sha'))
   AND ops._model_usage_cost(r.params->'completion',item.rate_card_id) IS NOT NULL
   ORDER BY ops._model_usage_cost(r.params->'completion',item.rate_card_id) DESC,r.at DESC LIMIT 1;
  IF receipt IS NOT NULL THEN
   outcome:=ops._settle_model_liability(item.request_id,receipt,'provider');
  ELSIF item.ended+interval '5 minutes'<=clock_timestamp() THEN
   SELECT r.params->'completion' INTO receipt FROM ops.admin_action r
    WHERE r.action IN ('model_completion_staged','model_receipt_intake','model_accounting_receipt')
    AND r.workspace_id=item.workspace_id AND r.target_id=item.request_id::text
    ORDER BY r.at DESC,r.id DESC LIMIT 1;
   outcome:=ops._settle_model_liability(item.request_id,receipt,'estimated');
  ELSE CONTINUE;
  END IF;
  IF (outcome->>'changed')::boolean THEN count:=count+1; END IF;
 END LOOP;
 RETURN count;
END $$;

-- Catch only our own ceiling failure, rolling back the provisional reservation
-- in a subtransaction. Other constraint failures must remain genuine errors.
CREATE OR REPLACE FUNCTION ops._reserve_model_call_before_reconciliation(p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE result jsonb; scope_total bigint; run_total bigint; scope_cap bigint; run_cap bigint; maximum bigint; refused text;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 maximum:=CASE WHEN p_request->>'role'='eval.case' AND p_request->>'priority'='batch' THEN 1000000 ELSE 500000 END;
 IF p_request ? 'budget_scope' THEN
  scope_cap:=(p_request->>'scope_cap_micro_usd')::bigint;
  run_cap:=(p_request->>'run_cap_micro_usd')::bigint;
  IF nullif(p_request->>'budget_scope','') IS NULL OR scope_cap IS NULL OR run_cap IS NULL
   OR scope_cap<1 OR scope_cap>maximum OR run_cap<1 OR run_cap>maximum THEN
   RAISE EXCEPTION 'invalid live budget' USING ERRCODE='23514'; END IF;
 END IF;
 BEGIN
  result:=ops._reserve_model_call_before_live(p_request);
  IF p_request ? 'budget_scope' AND (result->>'admitted')::boolean THEN
   SELECT coalesce(sum(s.amount_micro_usd),0),
    coalesce(sum(s.amount_micro_usd) FILTER(WHERE a.params->'run_ref'->>'agent_run_id'=p_request->'run_ref'->>'agent_run_id'
      OR a.params->'run_ref'->>'run_id'=p_request->'run_ref'->>'run_id'),0)
   INTO scope_total,run_total FROM ops.spend_entry s JOIN ops.admin_action a
    ON a.action='model_attempt_started' AND a.request_id=coalesce(s.model_call_id,s.id)
   WHERE a.params->>'budget_scope'=p_request->>'budget_scope';
   refused:=CASE WHEN scope_total>scope_cap THEN 'scope_cap' WHEN run_total>run_cap THEN 'run_cap' END;
   IF refused IS NOT NULL THEN RAISE EXCEPTION 'Model ceiling reached' USING ERRCODE='PBR01'; END IF;
  END IF;
 EXCEPTION WHEN SQLSTATE 'PBR01' THEN
  RETURN jsonb_build_object('admitted',false,'reason',refused,'attempt_id',null,'reserved',0);
 END;
 RETURN result;
END $$;

REVOKE ALL ON FUNCTION ops._model_usage_cost(jsonb,uuid),ops._settle_model_liability(uuid,jsonb,text),
 ops.record_model_accounting_receipt(uuid,jsonb),ops.reap_model_reservations() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.record_model_accounting_receipt(uuid,jsonb)
 TO rail_agent_writer,acq_writer,doc_writer,review_writer,rail_eval_runner;
GRANT EXECUTE ON FUNCTION ops.reap_model_reservations() TO job_runner,admin_ops;
RESET ROLE;

SET LOCAL ROLE data_owner;
CREATE OR REPLACE FUNCTION ops.intake_model_receipt(p_workspace uuid,p_attempt uuid,p_actor uuid,p_request uuid,p_receipt jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE a ops.admin_action; old ops.admin_action; r jsonb; sha text; outcome jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 IF NOT EXISTS(SELECT FROM app.user_account WHERE id=p_actor AND status='active' AND platform_role='admin') THEN
  RAISE EXCEPTION 'Active administrator required' USING ERRCODE='42501'; END IF;
 SELECT * INTO a FROM ops.admin_action WHERE action='model_attempt_started' AND request_id=p_attempt AND workspace_id=p_workspace;
 IF NOT FOUND THEN RAISE EXCEPTION 'Attempt unavailable' USING ERRCODE='42501'; END IF;
 -- The reaper has already fenced and settled a terminal legacy run. Its
 -- missing historical timestamp must not prevent a verified usage correction.
 IF (a.params->>'deadline_at' IS NULL AND NOT EXISTS(
  SELECT FROM ops.spend_entry WHERE model_call_id=p_attempt AND kind='settlement' AND settlement_basis='estimated'))
 OR (a.params->>'deadline_at')::timestamptz>clock_timestamp() THEN
  RAISE EXCEPTION 'Attempt may still be live' USING ERRCODE='55000'; END IF;
 IF p_request IS NULL OR jsonb_typeof(p_receipt) IS DISTINCT FROM 'object'
 OR NOT p_receipt ?& ARRAY['provider','evidence_sha','reason','result']
 OR EXISTS(SELECT FROM jsonb_object_keys(p_receipt) k WHERE k NOT IN ('provider','evidence_sha','reason','result'))
 OR jsonb_typeof(p_receipt->'provider') IS DISTINCT FROM 'string'
 OR p_receipt->>'provider' IS DISTINCT FROM a.params->>'provider'
 OR jsonb_typeof(p_receipt->'evidence_sha') IS DISTINCT FROM 'string'
 OR coalesce(p_receipt->>'evidence_sha','') !~ '^[0-9a-f]{64}$'
 OR jsonb_typeof(p_receipt->'reason') IS DISTINCT FROM 'string'
 OR length(btrim(p_receipt->>'reason')) NOT BETWEEN 1 AND 2000
 OR octet_length(p_receipt::text)>65536 THEN
  RAISE EXCEPTION 'Invalid provider receipt' USING ERRCODE='22023'; END IF;
 r:=p_receipt->'result';
 IF NOT ops._completion_valid(r) OR nullif(r->>'provider_request_id','') IS NULL THEN
  RAISE EXCEPTION 'Provider request identity required' USING ERRCODE='22023'; END IF;
 sha:=encode(sha256(convert_to(jsonb_build_array(p_attempt,a.params->>'provider',r)::text,'UTF8')),'hex');
 outcome:=jsonb_build_object('attempt_id',p_attempt,'receipt_sha',sha);
 SELECT * INTO old FROM ops.admin_action WHERE workspace_id=p_workspace AND request_id=p_request;
 IF FOUND THEN
  IF old.action<>'model_receipt_intake' OR old.target_id<>p_attempt::text OR old.actor_user_id<>p_actor OR old.params->'intake'<>p_receipt THEN
   RAISE EXCEPTION 'Conflicting intake replay' USING ERRCODE='22023'; END IF;
  RETURN old.result;
 END IF;
 -- Evidence bytes are immutable; a provider request stays bound to its attempt.
 IF EXISTS(SELECT FROM ops.admin_action WHERE action='model_receipt_intake'
 AND params->>'provider'=p_receipt->>'provider' AND params->'completion'->>'provider_request_id'=r->>'provider_request_id'
 AND (workspace_id<>p_workspace OR target_id<>p_attempt::text)) THEN
  RAISE EXCEPTION 'Provider request belongs to another attempt' USING ERRCODE='22023'; END IF;
 SELECT * INTO old FROM ops.admin_action WHERE action='model_receipt_intake'
 AND params->'intake'->>'evidence_sha'=p_receipt->>'evidence_sha' LIMIT 1;
 IF FOUND THEN
  IF old.workspace_id<>p_workspace OR old.target_id<>p_attempt::text OR old.params->'intake'<>p_receipt OR old.actor_user_id<>p_actor THEN
   RAISE EXCEPTION 'Conflicting provider evidence' USING ERRCODE='22023'; END IF;
  RETURN old.result;
 END IF;
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,reason,result)
 VALUES(p_workspace,p_actor,'model_receipt_intake','model_call',p_attempt::text,p_request,
  jsonb_build_object('receipt_sha',sha,'provider',a.params->>'provider','completion',r,'intake',p_receipt),p_receipt->>'reason',outcome);
 RETURN outcome;
END $$;
RESET ROLE;

-- Preserve the administrator's existing receipt/decision workflow after the
-- reaper has made a conservative settlement. A verified receipt can correct it.
SET LOCAL ROLE data_owner;
ALTER FUNCTION ops.reconcile_model_call(uuid,uuid,uuid,uuid,jsonb) RENAME TO _reconcile_model_call_before_estimates;
REVOKE ALL ON FUNCTION ops._reconcile_model_call_before_estimates(uuid,uuid,uuid,uuid,jsonb) FROM PUBLIC,admin_ops;
CREATE FUNCTION ops.reconcile_model_call(p_workspace uuid,p_attempt uuid,p_actor uuid,p_request uuid,p_decision jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE a ops.admin_action; old ops.admin_action; evidence jsonb; outcome jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 IF NOT EXISTS(SELECT FROM ops.spend_entry WHERE model_call_id=p_attempt AND kind='settlement' AND settlement_basis='estimated')
 OR p_decision->>'action' IS DISTINCT FROM 'settle' THEN
  RETURN ops._reconcile_model_call_before_estimates(p_workspace,p_attempt,p_actor,p_request,p_decision);
 END IF;
 IF NOT EXISTS(SELECT FROM app.user_account WHERE id=p_actor AND status='active' AND platform_role='admin') THEN
  RAISE EXCEPTION 'Active administrator required' USING ERRCODE='42501'; END IF;
 SELECT * INTO a FROM ops.admin_action WHERE action='model_attempt_started' AND request_id=p_attempt AND workspace_id=p_workspace;
 IF NOT FOUND THEN RAISE EXCEPTION 'Attempt unavailable' USING ERRCODE='42501'; END IF;
 IF p_request IS NULL OR jsonb_typeof(p_decision) IS DISTINCT FROM 'object'
 OR NOT p_decision ?& ARRAY['action','reason','receipt_sha','result']
 OR EXISTS(SELECT FROM jsonb_object_keys(p_decision) k WHERE k NOT IN ('action','reason','receipt_sha','result'))
 OR jsonb_typeof(p_decision->'reason') IS DISTINCT FROM 'string'
 OR length(btrim(p_decision->>'reason')) NOT BETWEEN 1 AND 2000
 OR octet_length(p_decision::text)>65536 THEN RAISE EXCEPTION 'Invalid decision' USING ERRCODE='22023'; END IF;
 SELECT * INTO old FROM ops.admin_action WHERE workspace_id=p_workspace AND request_id=p_request;
 IF FOUND THEN
  IF old.action<>'model_reconciliation' OR old.target_id<>p_attempt::text OR old.actor_user_id<>p_actor OR old.params<>p_decision THEN
   RAISE EXCEPTION 'Conflicting decision replay' USING ERRCODE='22023'; END IF;
  RETURN old.result;
 END IF;
 IF EXISTS(SELECT FROM ops.admin_action WHERE action='model_reconciliation' AND workspace_id=p_workspace
  AND target_id=p_attempt::text AND params->>'receipt_sha'=p_decision->>'receipt_sha') THEN
  RAISE EXCEPTION 'Receipt already decided' USING ERRCODE='22023'; END IF;
 SELECT params->'completion' INTO evidence FROM ops.admin_action
  WHERE action IN ('model_completion_staged','model_receipt_intake','model_accounting_receipt')
  AND target_id=p_attempt::text AND workspace_id=p_workspace AND params->>'receipt_sha'=p_decision->>'receipt_sha'
  AND params->>'provider'=a.params->>'provider';
 IF evidence IS NULL OR evidence<>p_decision->'result' OR (nullif(evidence->>'provider_request_id','') IS NULL
  AND NOT EXISTS(SELECT FROM raw.artifact WHERE sha256=evidence->>'response_artifact_sha')) THEN
  RAISE EXCEPTION 'Registered matching receipt required' USING ERRCODE='22023'; END IF;
 outcome:=ops._settle_model_liability(p_attempt,evidence,'provider')-'changed';
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,reason,result,at)
 VALUES(p_workspace,p_actor,'model_reconciliation','model_call',p_attempt::text,p_request,p_decision,p_decision->>'reason',outcome,clock_timestamp());
 RETURN outcome;
END $$;
REVOKE ALL ON FUNCTION ops.reconcile_model_call(uuid,uuid,uuid,uuid,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.reconcile_model_call(uuid,uuid,uuid,uuid,jsonb) TO admin_ops;
RESET ROLE;

SET LOCAL ROLE view_owner;
CREATE OR REPLACE VIEW admin.v_model_reconciliation AS
 SELECT a.workspace_id,a.request_id AS attempt_id,a.params->'run_ref' AS run_ref,
 a.params->>'provider' AS provider,a.params->>'role' AS role,
 (a.params->>'deadline_at')::timestamptz AS deadline_at,
 receipt.params->>'receipt_sha' AS receipt_sha,receipt.params->'completion' AS receipt,
 receipt.params->'completion'->>'response_artifact_sha' AS response_artifact_sha,
 coalesce((SELECT sum(s.amount_micro_usd) FROM ops.spend_entry s
   WHERE s.id=a.request_id OR (s.reverses_entry_id=a.request_id AND s.kind='release')),0) AS outstanding_reservation,
 (SELECT sum(s.amount_micro_usd) FROM ops.spend_entry s WHERE s.model_call_id=a.request_id AND s.kind IN ('settlement','adjustment')) AS settlement,
 CASE WHEN EXISTS(SELECT FROM ops.spend_entry s WHERE s.model_call_id=a.request_id AND s.kind='release') THEN 'settled'
      WHEN (a.params->>'deadline_at')::timestamptz>clock_timestamp() THEN 'pending' ELSE 'unresolved' END AS state,
 CASE WHEN EXISTS(SELECT FROM ops.spend_entry s WHERE s.model_call_id=a.request_id AND s.kind='settlement')
 THEN coalesce((SELECT params->>'basis' FROM ops.admin_action r WHERE r.action='model_liability_settled'
  AND r.target_id=a.request_id::text ORDER BY r.at DESC,r.id DESC LIMIT 1),'provider') END AS settlement_basis,
 a.params->>'budget_scope' AS budget_scope
 FROM ops.admin_action a LEFT JOIN LATERAL
  (SELECT params FROM ops.admin_action r WHERE r.action IN ('model_completion_staged','model_receipt_intake','model_accounting_receipt')
    AND r.target_id=a.request_id::text ORDER BY r.at DESC,r.id DESC LIMIT 1) receipt ON true
 WHERE a.action='model_attempt_started' AND a.params->>'admitted'='true';
RESET ROLE;

-- Corrections participate in every money ceiling and receipt projection.
SET LOCAL ROLE data_owner;
CREATE OR REPLACE FUNCTION ops.model_room_left(p_workspace uuid,p_role text,p_profile text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE pol jsonb; known bigint; held bigint; recent bigint; daily bigint; role_used bigint;
        calls bigint; state text; money bigint; caps jsonb; campaign bigint; daily_cap bigint; rolling_cap bigint; restricted_at bigint;
BEGIN
 pol := ops.model_policy(p_role);
 caps:=ops.model_config()->'caps';
 campaign:=least(5000000,(caps->>'campaign_micro_usd')::bigint);
 daily_cap:=least(2000000,(caps->>'document_daily_micro_usd')::bigint);
 rolling_cap:=least(3000000,(caps->>'rolling_seven_days_restricted_above')::bigint);
 restricted_at:=least(4000000,campaign*8/10,(caps->>'campaign_restricted_at')::bigint);
 IF campaign<=0 OR daily_cap<=0 OR rolling_cap<=0 OR restricted_at<=0 THEN RAISE EXCEPTION 'Invalid budget policy'; END IF;
 IF pol IS NULL OR p_profile NOT IN ('course','hosted') THEN RAISE EXCEPTION 'Unknown role/profile'; END IF;
 -- Outstanding reservations never age out: an unknown bill is not free tomorrow.
 WITH balances AS (
  SELECT s.id,s.kind,s.role_label,s.amount_micro_usd,coalesce(original.created_at,s.created_at) AS created_at,r.provider_profile FROM ops.spend_entry s JOIN ops.rate_card r ON r.id=s.rate_card_id LEFT JOIN LATERAL (SELECT created_at FROM ops.spend_entry first_charge WHERE first_charge.model_call_id=s.model_call_id AND first_charge.kind='settlement' ORDER BY created_at,id LIMIT 1) original ON s.kind='adjustment'
 ) SELECT
  coalesce(sum(amount_micro_usd) FILTER(WHERE kind IN ('settlement','adjustment')),0),
  coalesce(sum(amount_micro_usd) FILTER(WHERE kind IN ('reservation','release')),0),
  coalesce(sum(amount_micro_usd) FILTER(WHERE kind IN ('settlement','adjustment') AND created_at>=clock_timestamp()-interval '7 days'),0)
    +coalesce(sum(amount_micro_usd) FILTER(WHERE kind IN ('reservation','release')),0),
  coalesce(sum(amount_micro_usd) FILTER(WHERE role_label LIKE 'doc.%' AND
     (kind IN ('reservation','release') OR (kind IN ('settlement','adjustment') AND created_at>=date_trunc('day',clock_timestamp() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'))),0),
  coalesce(sum(amount_micro_usd) FILTER(WHERE role_label=p_role),0)
 INTO known,held,recent,daily,role_used FROM balances WHERE provider_profile='hosted';
 state := CASE WHEN known+held>=campaign THEN 'off'
               WHEN recent>rolling_cap OR known+held>=restricted_at THEN 'restricted' ELSE 'normal' END;
 SELECT count(*) INTO calls FROM ops.admin_action WHERE action='model_attempt_started'
   AND params->>'role'=p_role AND params->>'profile'=p_profile AND params->>'admitted'='true'
   AND at>=date_trunc('day',clock_timestamp() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC';
 money := greatest(0,campaign-known-held);
 IF p_role LIKE 'doc.%' THEN money:=least(money,greatest(0,daily_cap-daily)); END IF;
 IF pol->>'cap_micro_usd' IS NOT NULL THEN money:=least(money,greatest(0,(pol->>'cap_micro_usd')::bigint-role_used)); END IF;
 RETURN jsonb_build_object('money_left',CASE WHEN p_profile='hosted' THEN money ELSE NULL END,
   'calls_left_today',greatest(0,(pol->>'calls_per_day')::bigint-calls),'state',state,
   'known_spend',known,'reserved',held,'document_daily',daily,'role_used',role_used,'campaign_cap',campaign,'document_daily_cap',daily_cap);
END $$;

CREATE OR REPLACE FUNCTION eval.agentic_receipts(c jsonb) RETURNS jsonb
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
     AND model_call_id=a.request_id AND kind IN ('settlement','adjustment')) s ON true
 WHERE a.workspace_id=(c->>'workspace_id')::uuid AND a.action='model_attempt_started'
   AND a.params#>>'{run_ref,agent_run_id}'=c->>'agent_run_id' AND a.params->>'admitted'='true';
 RETURN jsonb_build_object('attempts',rows,'complete',NOT EXISTS(
   SELECT FROM jsonb_array_elements(rows) r WHERE r->>'settled_micro_usd' IS NULL
     OR r->>'latency_ms' IS NULL OR r->>'usage_known' IS DISTINCT FROM 'true'));
END $$;
REVOKE ALL ON FUNCTION eval.agentic_receipts(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.agentic_receipts(jsonb) TO rail_eval_runner;

RESET ROLE;
