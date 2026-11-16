-- BR: immutable receipts and named maintenance of uncertain model charges.
-- No business tables; the existing audit and signed spend ledgers remain authoritative.
SET LOCAL ROLE data_owner;

CREATE FUNCTION ops._completion_valid(r jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog AS $$
DECLARE u jsonb;
BEGIN
 IF jsonb_typeof(r) IS DISTINCT FROM 'object' OR octet_length(r::text)>65536
 OR NOT r ?& ARRAY['status','usage','latency_ms','ttft_ms','provider_request_id','response_artifact_sha']
 OR EXISTS(SELECT FROM jsonb_object_keys(r) k WHERE k NOT IN
 ('status','usage','latency_ms','ttft_ms','provider_request_id','response_artifact_sha'))
 OR coalesce(r->>'status','') NOT IN ('ok','error','timeout','refused','rejected')
 OR jsonb_typeof(r->'latency_ms')<>'number'
 OR coalesce(r->>'latency_ms','') !~ '^[0-9]+$'
 OR (r->>'ttft_ms' IS NOT NULL AND (jsonb_typeof(r->'ttft_ms')<>'number' OR r->>'ttft_ms' !~ '^[0-9]+$'))
 OR (r->>'response_artifact_sha' IS NOT NULL AND r->>'response_artifact_sha' !~ '^[0-9a-f]{64}$')
 OR (r->'provider_request_id'<>'null'::jsonb AND jsonb_typeof(r->'provider_request_id')<>'string') THEN RETURN false; END IF;
 u:=r->'usage';
 IF u<>'null'::jsonb THEN
  IF jsonb_typeof(u)<>'object' THEN RETURN false; END IF;
  IF EXISTS(SELECT FROM jsonb_each(u) x WHERE x.key NOT IN ('input','cached','cache_write','output','reasoning')
   OR (x.value<>'null'::jsonb AND (jsonb_typeof(x.value)<>'number' OR x.value::text !~ '^[0-9]+$'))) THEN RETURN false; END IF;
 END IF;
 RETURN true;
END $$;

ALTER FUNCTION ops.record_model_call(uuid,jsonb) RENAME TO _record_model_call_before_reconciliation;
REVOKE ALL ON FUNCTION ops._record_model_call_before_reconciliation(uuid,jsonb)
 FROM PUBLIC,rail_agent_writer,acq_writer,doc_writer,review_writer,rail_eval_runner;

CREATE FUNCTION ops.record_model_call(p_attempt uuid,p_result jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE expires timestamptz; result jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 SELECT (params->>'deadline_at')::timestamptz INTO expires FROM ops.admin_action
 WHERE action='model_attempt_started' AND request_id=p_attempt;
 IF expires<=clock_timestamp() THEN RAISE EXCEPTION 'Attempt deadline ended' USING ERRCODE='55000'; END IF;
 result:=ops._record_model_call_before_reconciliation(p_attempt,p_result);
 IF expires<=clock_timestamp() THEN RAISE EXCEPTION 'Attempt deadline ended' USING ERRCODE='55000'; END IF;
 RETURN result;
END $$;

ALTER FUNCTION ops.reserve_model_call(jsonb) RENAME TO _reserve_model_call_before_reconciliation;
REVOKE ALL ON FUNCTION ops._reserve_model_call_before_reconciliation(jsonb)
 FROM PUBLIC,rail_agent_writer,acq_writer,doc_writer,review_writer,rail_eval_runner;

CREATE FUNCTION ops.reserve_model_call(p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE prior uuid;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 IF (p_request->>'deadline_at')::timestamptz<=clock_timestamp() THEN
  RAISE EXCEPTION 'Attempt deadline ended' USING ERRCODE='55000'; END IF;
 SELECT a.request_id INTO prior FROM ops.admin_action a
 WHERE a.action='model_attempt_started' AND a.params->>'admitted'='true'
 AND a.workspace_id=(p_request->>'workspace_id')::uuid AND a.params->>'role'=p_request->>'role'
 AND a.params->'run_ref'=p_request->'run_ref'
 AND (NOT EXISTS(SELECT FROM ops.model_call m WHERE m.id=a.request_id)
      OR EXISTS(SELECT FROM ops.spend_entry s WHERE s.id=a.request_id AND s.kind='reservation'
        AND NOT EXISTS(SELECT FROM ops.spend_entry released WHERE released.reverses_entry_id=s.id AND released.kind='release')))
 ORDER BY a.at LIMIT 1;
 IF prior IS NOT NULL THEN RETURN jsonb_build_object('admitted',false,'reason','unresolved_attempt','attempt_id',prior); END IF;
 RETURN ops._reserve_model_call_before_reconciliation(p_request);
END $$;

CREATE FUNCTION ops.stage_model_completion(p_attempt uuid,p_result jsonb,p_expires_at timestamptz) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE a ops.admin_action; sha text; receipt jsonb; old jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 SELECT * INTO a FROM ops.admin_action WHERE action='model_attempt_started' AND request_id=p_attempt;
 IF NOT FOUND OR a.params->>'admitted'<>'true' OR NOT ops._completion_valid(p_result) THEN
  RAISE EXCEPTION 'Invalid completion receipt' USING ERRCODE='22023'; END IF;
 IF p_expires_at IS NULL OR p_expires_at<=clock_timestamp()
 OR (a.params->>'deadline_at')::timestamptz IS DISTINCT FROM p_expires_at THEN
  RAISE EXCEPTION 'Attempt deadline ended' USING ERRCODE='55000'; END IF;
 sha:=encode(sha256(convert_to(jsonb_build_array(p_attempt,a.params->>'provider',p_result)::text,'UTF8')),'hex');
 receipt:=jsonb_build_object('attempt_id',p_attempt,'receipt_sha',sha);
 SELECT result INTO old FROM ops.admin_action WHERE action='model_completion_staged' AND target_id=p_attempt::text AND params->>'receipt_sha'=sha;
 IF FOUND THEN RETURN old; END IF;
 INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result)
 VALUES(a.workspace_id,'model_completion_staged','model_call',p_attempt::text,uuidv7(),
  jsonb_build_object('receipt_sha',sha,'provider',a.params->>'provider','completion',p_result,'expires_at',p_expires_at),receipt);
 IF p_expires_at<=clock_timestamp() THEN RAISE EXCEPTION 'Attempt deadline ended' USING ERRCODE='55000'; END IF;
 RETURN receipt;
END $$;

-- Operator attestation registers metadata only; it never settles or restarts work.
CREATE FUNCTION ops.intake_model_receipt(p_workspace uuid,p_attempt uuid,p_actor uuid,p_request uuid,p_receipt jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE a ops.admin_action; old ops.admin_action; r jsonb; sha text; outcome jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 IF NOT EXISTS(SELECT FROM app.user_account WHERE id=p_actor AND status='active' AND platform_role='admin') THEN
  RAISE EXCEPTION 'Active administrator required' USING ERRCODE='42501'; END IF;
 SELECT * INTO a FROM ops.admin_action WHERE action='model_attempt_started' AND request_id=p_attempt AND workspace_id=p_workspace;
 IF NOT FOUND THEN RAISE EXCEPTION 'Attempt unavailable' USING ERRCODE='42501'; END IF;
 IF a.params->>'deadline_at' IS NULL OR (a.params->>'deadline_at')::timestamptz>clock_timestamp() THEN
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
SET LOCAL ROLE view_owner;
CREATE VIEW admin.v_model_reconciliation AS
 SELECT a.workspace_id,a.request_id AS attempt_id,a.params->'run_ref' AS run_ref,
 a.params->>'provider' AS provider,a.params->>'role' AS role,
 (a.params->>'deadline_at')::timestamptz AS deadline_at,
 receipt.params->>'receipt_sha' AS receipt_sha,receipt.params->'completion' AS receipt,
 receipt.params->'completion'->>'response_artifact_sha' AS response_artifact_sha,
 coalesce((SELECT sum(s.amount_micro_usd) FROM ops.spend_entry s
   WHERE s.id=a.request_id OR (s.reverses_entry_id=a.request_id AND s.kind='release')),0) AS outstanding_reservation,
 (SELECT sum(s.amount_micro_usd) FROM ops.spend_entry s WHERE s.model_call_id=a.request_id AND s.kind='settlement') AS settlement,
 CASE WHEN EXISTS(SELECT FROM ops.spend_entry s WHERE s.model_call_id=a.request_id AND s.kind='release') THEN 'settled'
      WHEN (a.params->>'deadline_at')::timestamptz>clock_timestamp() THEN 'pending' ELSE 'unresolved' END AS state
 FROM ops.admin_action a LEFT JOIN LATERAL
  (SELECT params FROM ops.admin_action r WHERE r.action IN ('model_completion_staged','model_receipt_intake') AND r.target_id=a.request_id::text ORDER BY r.at DESC,r.id DESC LIMIT 1) receipt ON true
 WHERE a.action='model_attempt_started' AND a.params->>'admitted'='true';

GRANT SELECT ON admin.v_model_reconciliation TO admin_ro,admin_ops;
RESET ROLE;
SET LOCAL ROLE data_owner;

CREATE FUNCTION ops.reconcile_model_call(p_workspace uuid,p_attempt uuid,p_actor uuid,p_request uuid,p_decision jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE a ops.admin_action; old ops.admin_action; evidence jsonb; r jsonb; u jsonb;
 reservation ops.spend_entry; rate ops.rate_card; cost bigint; outcome jsonb;
BEGIN
 PERFORM pg_advisory_xact_lock(718020001);
 IF NOT EXISTS(SELECT FROM app.user_account WHERE id=p_actor AND status='active' AND platform_role='admin') THEN
  RAISE EXCEPTION 'Active administrator required' USING ERRCODE='42501'; END IF;
 SELECT * INTO a FROM ops.admin_action WHERE action='model_attempt_started' AND request_id=p_attempt AND workspace_id=p_workspace;
 IF NOT FOUND THEN RAISE EXCEPTION 'Attempt unavailable' USING ERRCODE='42501'; END IF;
 IF jsonb_typeof(p_decision) IS DISTINCT FROM 'object'
 OR NOT p_decision ?& ARRAY['action','reason','receipt_sha','result']
 OR EXISTS(SELECT FROM jsonb_object_keys(p_decision) k WHERE k NOT IN ('action','reason','receipt_sha','result'))
 OR coalesce(p_decision->>'action','') NOT IN ('settle','retain')
 OR jsonb_typeof(p_decision->'reason')<>'string' OR length(btrim(p_decision->>'reason')) NOT BETWEEN 1 AND 2000
 OR octet_length(p_decision::text)>65536 THEN RAISE EXCEPTION 'Invalid decision' USING ERRCODE='22023'; END IF;
 SELECT * INTO old FROM ops.admin_action WHERE workspace_id=p_workspace AND request_id=p_request;
 IF FOUND THEN
  IF old.action<>'model_reconciliation' OR old.target_id<>p_attempt::text OR old.actor_user_id<>p_actor OR old.params<>p_decision THEN
   RAISE EXCEPTION 'Conflicting decision replay' USING ERRCODE='22023'; END IF;
  RETURN old.result;
 END IF;
 IF p_decision->>'receipt_sha' IS NOT NULL AND EXISTS(SELECT FROM ops.admin_action
  WHERE action='model_reconciliation' AND workspace_id=p_workspace AND target_id=p_attempt::text
   AND params->>'receipt_sha'=p_decision->>'receipt_sha') THEN
  RAISE EXCEPTION 'Receipt already decided' USING ERRCODE='22023'; END IF;
 -- Undated pre-upgrade attempts require explicit owner maintenance; age is not proof.
 IF a.params->>'deadline_at' IS NULL OR (a.params->>'deadline_at')::timestamptz>clock_timestamp() THEN
  RAISE EXCEPTION 'Attempt may still be live' USING ERRCODE='55000'; END IF;
 IF p_decision->>'action'='retain' THEN
  IF p_decision->'result'<>'null'::jsonb THEN RAISE EXCEPTION 'Retain has no result' USING ERRCODE='22023'; END IF;
  outcome:=jsonb_build_object('attempt_id',p_attempt,'state','unresolved','settled',null);
 ELSE
  r:=p_decision->'result';
  IF NOT ops._completion_valid(r) THEN RAISE EXCEPTION 'Invalid completion' USING ERRCODE='22023'; END IF;
  SELECT params->'completion' INTO evidence FROM ops.admin_action
   WHERE action IN ('model_completion_staged','model_receipt_intake') AND target_id=p_attempt::text AND workspace_id=p_workspace
    AND params->>'receipt_sha'=p_decision->>'receipt_sha' AND params->>'provider'=a.params->>'provider';
  IF evidence IS NULL OR evidence<>r OR (nullif(r->>'provider_request_id','') IS NULL
   AND NOT EXISTS(SELECT FROM raw.artifact WHERE sha256=r->>'response_artifact_sha')) THEN
   RAISE EXCEPTION 'Registered matching receipt required' USING ERRCODE='22023'; END IF;
  u:=r->'usage';
  IF u->>'input' IS NULL OR u->>'cached' IS NULL OR u->>'cache_write' IS NULL OR u->>'output' IS NULL
    OR (u->>'cached')::bigint+(u->>'cache_write')::bigint>(u->>'input')::bigint THEN
   RAISE EXCEPTION 'Complete usage required' USING ERRCODE='22023'; END IF;
  SELECT * INTO reservation FROM ops.spend_entry WHERE id=p_attempt AND kind='reservation';
  SELECT * INTO rate FROM ops.rate_card WHERE id=reservation.rate_card_id;
  IF rate.id IS NULL THEN RAISE EXCEPTION 'Reservation rate unavailable'; END IF;
  SELECT amount_micro_usd INTO cost FROM ops.spend_entry WHERE model_call_id=p_attempt AND kind='settlement';
  IF NOT FOUND THEN
   IF NOT EXISTS(SELECT FROM ops.model_call WHERE id=p_attempt) THEN
    outcome:=ops._record_model_call_before_reconciliation(p_attempt,r);
    cost:=(outcome->>'settled')::bigint;
   ELSE
    -- Retain the original model row, including its unknown usage; append money facts.
    cost:=ceil((((u->>'input')::numeric-(u->>'cached')::numeric-(u->>'cache_write')::numeric)*rate.input_micro_usd_per_million
     +(u->>'cached')::numeric*rate.cached_micro_usd_per_million+(u->>'cache_write')::numeric*rate.cache_write_micro_usd_per_million
     +(u->>'output')::numeric*rate.output_micro_usd_per_million)/1000000)::bigint;
    INSERT INTO ops.spend_entry(workspace_id,kind,allowance,role_label,amount_micro_usd,rate_card_id,model_call_id,agent_run_id,run_id,reverses_entry_id)
    VALUES(reservation.workspace_id,'settlement',reservation.allowance,reservation.role_label,cost,rate.id,p_attempt,reservation.agent_run_id,reservation.run_id,null),
      (reservation.workspace_id,'release',reservation.allowance,reservation.role_label,-reservation.amount_micro_usd,rate.id,p_attempt,reservation.agent_run_id,reservation.run_id,reservation.id);
   END IF;
  ELSE
   IF NOT EXISTS(SELECT FROM ops.admin_action WHERE target_id=p_attempt::text AND
      ((action='model_reconciliation' AND params->'result'=r) OR (action='model_attempt_finished' AND params=r))) THEN
    RAISE EXCEPTION 'Conflicting settlement' USING ERRCODE='22023'; END IF;
  END IF;
  outcome:=jsonb_build_object('attempt_id',p_attempt,'state','settled','settled',cost);
 END IF;
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,reason,result)
 VALUES(p_workspace,p_actor,'model_reconciliation','model_call',p_attempt::text,p_request,p_decision,p_decision->>'reason',outcome);
 PERFORM ops.model_log_state(p_workspace);
 RETURN outcome;
END $$;

REVOKE ALL ON FUNCTION ops._completion_valid(jsonb),ops.reserve_model_call(jsonb),ops.record_model_call(uuid,jsonb),
 ops.stage_model_completion(uuid,jsonb,timestamptz),ops.intake_model_receipt(uuid,uuid,uuid,uuid,jsonb),ops.reconcile_model_call(uuid,uuid,uuid,uuid,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION ops.reserve_model_call(jsonb),ops.record_model_call(uuid,jsonb),ops.stage_model_completion(uuid,jsonb,timestamptz)
 TO rail_agent_writer,acq_writer,doc_writer,review_writer,rail_eval_runner;
GRANT USAGE ON SCHEMA ops TO admin_ops;
GRANT EXECUTE ON FUNCTION ops.reconcile_model_call(uuid,uuid,uuid,uuid,jsonb),ops.intake_model_receipt(uuid,uuid,uuid,uuid,jsonb) TO admin_ops;
RESET ROLE;
