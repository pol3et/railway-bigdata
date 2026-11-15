-- G: immutable attempts. The reservation ID is also the eventual model-call ID.
-- ops.admin_action holds the durable start envelope; no pending mutable call row.
SET LOCAL ROLE data_owner;

CREATE FUNCTION ops.model_config() RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT params FROM ops.admin_action
 WHERE action='set_policy' AND target_kind='model_policy' AND target_id='gateway'
 ORDER BY at DESC,id DESC LIMIT 1
$$;

CREATE FUNCTION ops.model_policy(p_role text) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT ops.model_config()->'roles'->p_role
$$;

CREATE FUNCTION ops.model_room_left(p_workspace uuid,p_role text,p_profile text) RETURNS jsonb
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
  SELECT s.*,r.provider_profile FROM ops.spend_entry s JOIN ops.rate_card r ON r.id=s.rate_card_id
 ) SELECT
  coalesce(sum(amount_micro_usd) FILTER(WHERE kind='settlement'),0),
  coalesce(sum(amount_micro_usd) FILTER(WHERE kind IN ('reservation','release')),0),
  coalesce(sum(amount_micro_usd) FILTER(WHERE kind='settlement' AND created_at>=clock_timestamp()-interval '7 days'),0)
    +coalesce(sum(amount_micro_usd) FILTER(WHERE kind IN ('reservation','release')),0),
  coalesce(sum(amount_micro_usd) FILTER(WHERE role_label LIKE 'doc.%' AND
     (kind IN ('reservation','release') OR (kind='settlement' AND created_at>=date_trunc('day',clock_timestamp() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'))),0),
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

CREATE FUNCTION ops.model_log_state(p_workspace uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE current_state text; previous_state text;
BEGIN
 current_state := ops.model_room_left(p_workspace,'eval.case','hosted')->>'state';
 SELECT result->>'state' INTO previous_state FROM ops.admin_action
 WHERE action='ledger_state_change' AND target_id='hosted' ORDER BY at DESC,id DESC LIMIT 1;
 IF current_state IS DISTINCT FROM coalesce(previous_state,'normal') THEN
  INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result,at)
  VALUES(p_workspace,'ledger_state_change','model_profile','hosted',uuidv7(),'{}',
    jsonb_build_object('state',current_state,'previous',coalesce(previous_state,'normal')),clock_timestamp());
 END IF;
END $$;

CREATE FUNCTION ops.record_model_call(p_attempt uuid,p_result jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE req jsonb; reservation ops.spend_entry; rate ops.rate_card; u jsonb;
        complete_usage boolean; cost bigint; usage_valid boolean; existing ops.model_call;
BEGIN
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Model ledger requires READ COMMITTED'; END IF;
 PERFORM pg_advisory_xact_lock(718020001);
 SELECT * INTO existing FROM ops.model_call WHERE id=p_attempt;
 IF FOUND THEN
   IF NOT EXISTS(SELECT FROM ops.admin_action WHERE action='model_attempt_finished'
      AND target_id=p_attempt::text AND params=p_result) THEN
     RAISE EXCEPTION 'Conflicting attempt completion'; END IF;
   RETURN jsonb_build_object('attempt_id',p_attempt,'settled',(SELECT amount_micro_usd
       FROM ops.spend_entry WHERE model_call_id=p_attempt AND kind='settlement'));
 END IF;
 SELECT params INTO req FROM ops.admin_action WHERE action='model_attempt_started' AND request_id=p_attempt;
 IF req IS NULL THEN RAISE EXCEPTION 'Unknown attempt'; END IF;
 IF p_result->>'status' NOT IN ('ok','error','timeout','refused','rejected') OR p_result->>'status' IS NULL THEN
   RAISE EXCEPTION 'Invalid model outcome'; END IF;
 SELECT * INTO reservation FROM ops.spend_entry WHERE id=p_attempt AND kind='reservation';
 IF reservation.id IS NOT NULL THEN SELECT * INTO rate FROM ops.rate_card WHERE id=reservation.rate_card_id; END IF;
 u := p_result->'usage';
 usage_valid := u IS NOT NULL AND jsonb_typeof(u)='object';
 IF usage_valid THEN
   IF EXISTS(SELECT 1 FROM jsonb_each(u) x WHERE x.key NOT IN ('input','cached','cache_write','output','reasoning')
     OR (x.value<>'null'::jsonb AND (jsonb_typeof(x.value)<>'number' OR x.value::text !~ '^[0-9]+$'))) THEN
     RAISE EXCEPTION 'Invalid usage'; END IF;
 END IF;
 complete_usage := coalesce(usage_valid AND u->>'input' IS NOT NULL AND u->>'cached' IS NOT NULL
    AND u->>'cache_write' IS NOT NULL AND u->>'output' IS NOT NULL,false);
 IF complete_usage THEN
  IF (u->>'cached')::bigint+(u->>'cache_write')::bigint>(u->>'input')::bigint THEN RAISE EXCEPTION 'Inconsistent usage'; END IF;
  IF rate.id IS NOT NULL THEN
   cost := ceil((((u->>'input')::numeric-(u->>'cached')::numeric-(u->>'cache_write')::numeric)*rate.input_micro_usd_per_million
       +(u->>'cached')::numeric*rate.cached_micro_usd_per_million
       +(u->>'cache_write')::numeric*rate.cache_write_micro_usd_per_million
       +(u->>'output')::numeric*rate.output_micro_usd_per_million)/1000000)::bigint;
  END IF;
 END IF;
 INSERT INTO ops.model_call(id,workspace_id,role_label,model_profile,provider,model_id,model_revision,
   prompt_version,prefix_hash,input_digest,input_tokens,cached_tokens,cache_write_tokens,output_tokens,
   reasoning_tokens,usage_known,ttft_ms,latency_ms,status,retry_reason,attempt_no,provider_request_id,
   response_artifact_sha,capability_record_sha,role_setting_version,agent_run_id,tool_call_id,run_id,reading_id)
 VALUES(p_attempt,(req->>'workspace_id')::uuid,req->>'role',req->>'profile',req->>'provider',req->>'model_id',
   req->>'model_revision',req->>'prompt_version',req->>'prefix_hash',req->>'input_digest',
   CASE WHEN usage_valid THEN (u->>'input')::bigint END,CASE WHEN usage_valid THEN (u->>'cached')::bigint END,
   CASE WHEN usage_valid THEN (u->>'cache_write')::bigint END,CASE WHEN usage_valid THEN (u->>'output')::bigint END,
   CASE WHEN usage_valid THEN (u->>'reasoning')::bigint END,coalesce(usage_valid AND EXISTS(SELECT FROM jsonb_each(u) x WHERE x.value<>'null'::jsonb),false),
   (p_result->>'ttft_ms')::integer,(p_result->>'latency_ms')::integer,p_result->>'status',
   coalesce(p_result->>'retry_reason',req->>'retry_reason'),coalesce((req->>'attempt_no')::integer,1),
   p_result->>'provider_request_id',p_result->>'response_artifact_sha',req->>'capability_record_sha',
   req->>'role_setting_version',(req->'run_ref'->>'agent_run_id')::uuid,(req->'run_ref'->>'tool_call_id')::uuid,
   (req->'run_ref'->>'run_id')::uuid,(req->'run_ref'->>'reading_id')::uuid);
 IF cost IS NOT NULL THEN
  INSERT INTO ops.spend_entry(workspace_id,kind,allowance,role_label,amount_micro_usd,rate_card_id,
    model_call_id,agent_run_id,run_id,reverses_entry_id,created_at)
  VALUES(reservation.workspace_id,'settlement',reservation.allowance,reservation.role_label,cost,rate.id,
    p_attempt,reservation.agent_run_id,reservation.run_id,NULL,clock_timestamp()),
   (reservation.workspace_id,'release',reservation.allowance,reservation.role_label,-reservation.amount_micro_usd,rate.id,
    p_attempt,reservation.agent_run_id,reservation.run_id,reservation.id,clock_timestamp());
 END IF;
 INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result,at)
 VALUES((req->>'workspace_id')::uuid,'model_attempt_finished','model_call',p_attempt::text,uuidv7(),p_result,
   jsonb_build_object('settled',cost),clock_timestamp());
 PERFORM ops.model_log_state((req->>'workspace_id')::uuid);
 RETURN jsonb_build_object('attempt_id',p_attempt,'settled',cost);
END $$;

CREATE FUNCTION ops.reserve_model_call(p_request jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE req jsonb:=p_request; pol jsonb; ref jsonb; ws uuid; attempt uuid:=uuidv7();
        rate ops.rate_card; amount bigint; info jsonb; reason text; prior record;
        owner_session boolean:=false; budget text; agent uuid; job uuid; attempt_number integer;
BEGIN
 IF current_setting('transaction_isolation')<>'read committed' THEN RAISE EXCEPTION 'Model ledger requires READ COMMITTED'; END IF;
 PERFORM pg_advisory_xact_lock(718020001);
 ws := (req->>'workspace_id')::uuid; ref:=req->'run_ref'; pol:=ops.model_policy(req->>'role');
 IF pol IS NULL OR req->>'role_setting_version' IS DISTINCT FROM ops.model_config()->>'version'
   OR req->>'priority' IS DISTINCT FROM pol->>'priority'
   OR req->>'profile' NOT IN ('course','hosted') OR req->>'profile' IS NULL
   OR nullif(req->>'provider','') IS NULL OR nullif(req->>'model_id','') IS NULL
   OR nullif(req->>'prompt_version','') IS NULL OR req->>'input_digest' !~ '^[0-9a-f]{64}$'
   OR req->>'input_digest' IS NULL OR nullif(ref->>'step','') IS NULL
   OR (req->>'input_bound')::bigint<0 OR (req->>'max_output_tokens')::bigint<0
   OR req->>'input_bound' IS NULL OR req->>'max_output_tokens' IS NULL THEN
  RAISE EXCEPTION 'Invalid model request'; END IF;
 IF ref->>'kind'='job' AND ref->>'agent_run_id' IS NULL AND ref->>'tool_call_id' IS NULL THEN
  job:=(ref->>'run_id')::uuid;
  IF job IS NULL OR NOT EXISTS(SELECT FROM ops.run WHERE id=job AND workspace_id=ws) THEN RAISE EXCEPTION 'Invalid job scope'; END IF;
 ELSIF ref->>'kind'='agent' AND ref->>'run_id' IS NULL AND ref->>'reading_id' IS NULL THEN
  agent:=(ref->>'agent_run_id')::uuid;
  SELECT u.platform_role='admin',a.budget_profile INTO owner_session,budget FROM conv.agent_run a
    JOIN conv.conversation c ON c.id=a.conversation_id AND c.workspace_id=a.workspace_id
    JOIN app.user_account u ON u.id=c.created_by AND u.status='active'
    WHERE a.id=agent AND a.workspace_id=ws;
  IF NOT FOUND THEN RAISE EXCEPTION 'Invalid agent scope'; END IF;
 ELSE RAISE EXCEPTION 'Invalid run_ref'; END IF;
 IF ref->>'reading_id' IS NOT NULL AND NOT EXISTS(SELECT FROM core.reading WHERE id=(ref->>'reading_id')::uuid) THEN
   RAISE EXCEPTION 'Invalid reading'; END IF;
 IF ref->>'tool_call_id' IS NOT NULL AND NOT EXISTS(SELECT FROM conv.tool_call WHERE id=(ref->>'tool_call_id')::uuid
   AND agent_run_id=agent AND workspace_id=ws) THEN RAISE EXCEPTION 'Invalid tool scope'; END IF;
 IF req->>'prefix_hash' IS NOT NULL AND req->>'prefix_hash' !~ '^[0-9a-f]{64}$' THEN RAISE EXCEPTION 'Invalid prefix hash'; END IF;
 IF req->>'capability_record_sha' IS NOT NULL AND NOT EXISTS(SELECT FROM raw.artifact WHERE sha256=req->>'capability_record_sha') THEN
   RAISE EXCEPTION 'Unregistered capability record'; END IF;
 -- A paid response can be reused only within the workspace and same profile/settings.
 SELECT c.id,c.response_artifact_sha INTO prior FROM ops.model_call c WHERE c.workspace_id=ws
   AND c.role_label=req->>'role' AND c.model_profile=req->>'profile' AND c.model_id=req->>'model_id'
   AND c.prompt_version=req->>'prompt_version' AND c.input_digest=req->>'input_digest'
   AND c.role_setting_version=req->>'role_setting_version' AND c.status='ok'
   AND c.response_artifact_sha IS NOT NULL ORDER BY c.created_at DESC LIMIT 1;
 IF FOUND THEN RETURN jsonb_build_object('admitted',false,'reason','reused','attempt_id',prior.id,
    'response_artifact_sha',prior.response_artifact_sha,'reserved',0); END IF;
 SELECT a.request_id INTO prior FROM ops.admin_action a WHERE a.action='model_attempt_started'
   AND a.workspace_id=ws AND a.params->>'role'=req->>'role' AND a.params->>'profile'=req->>'profile'
   AND a.params->>'model_id'=req->>'model_id' AND a.params->>'input_digest'=req->>'input_digest'
   AND a.params->>'prompt_version'=req->>'prompt_version' AND a.params->>'admitted'='true'
   AND NOT EXISTS(SELECT FROM ops.model_call c WHERE c.id=a.request_id) LIMIT 1;
 IF FOUND THEN RETURN jsonb_build_object('admitted',false,'reason','unresolved_attempt','attempt_id',prior.request_id); END IF;
 SELECT * INTO rate FROM ops.rate_card WHERE provider_profile=req->>'profile' AND model_id=req->>'model_id'
   AND valid_from<=clock_timestamp() ORDER BY valid_from DESC,id DESC LIMIT 1;
 IF rate.id IS NULL THEN reason:='unknown_rate';
 ELSE amount:=ceil(((req->>'input_bound')::numeric*greatest(rate.input_micro_usd_per_million,
        rate.cached_micro_usd_per_million,rate.cache_write_micro_usd_per_million)
        +(req->>'max_output_tokens')::numeric*rate.output_micro_usd_per_million)/1000000)::bigint;
 END IF;
 info:=ops.model_room_left(ws,req->>'role',req->>'profile');
 PERFORM ops.model_log_state(ws);
 IF reason IS NULL AND (info->>'calls_left_today')::bigint=0 THEN reason:='daily_calls'; END IF;
 IF reason IS NULL AND req->>'profile'='hosted' THEN
  IF NOT (pol->>'hosted_allowed')::boolean THEN reason:='hosted_disabled';
  ELSIF (info->>'known_spend')::bigint+(info->>'reserved')::bigint+amount>(info->>'campaign_cap')::bigint OR info->>'state'='off' THEN reason:='campaign_cap';
  ELSIF req->>'role' LIKE 'doc.%' AND (info->>'document_daily')::bigint+amount>(info->>'document_daily_cap')::bigint THEN reason:='document_daily_cap';
  ELSIF pol->>'cap_micro_usd' IS NOT NULL AND (info->>'role_used')::bigint+amount>(pol->>'cap_micro_usd')::bigint THEN reason:='role_cap';
  ELSIF info->>'state'='restricted' AND NOT (pol->>'allowance'='evaluation' OR
        (owner_session AND req->>'priority'='interactive' AND budget IN ('quick','standard'))) THEN reason:='restricted';
  END IF;
 END IF;
 SELECT coalesce(max(c.attempt_no),0)+1 INTO attempt_number FROM ops.model_call c
 WHERE c.workspace_id=ws AND c.role_label=req->>'role' AND c.model_profile=req->>'profile'
   AND c.model_id=req->>'model_id' AND c.input_digest=req->>'input_digest'
   AND c.prompt_version=req->>'prompt_version';
 req:=req||jsonb_build_object('attempt_no',attempt_number,'admitted',reason IS NULL,'reserved',amount,'queue',pol->>'queue');
 INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result,at)
 VALUES(ws,'model_attempt_started','model_call',attempt::text,attempt,req,
        jsonb_build_object('admitted',reason IS NULL,'reason',reason),clock_timestamp());
 IF reason IS NOT NULL THEN
   PERFORM ops.record_model_call(attempt,jsonb_build_object('status','refused','retry_reason',reason));
 ELSE
   INSERT INTO ops.spend_entry(id,workspace_id,kind,allowance,role_label,amount_micro_usd,rate_card_id,agent_run_id,run_id,created_at)
   VALUES(attempt,ws,'reservation',pol->>'allowance',req->>'role',amount,rate.id,agent,job,clock_timestamp());
   PERFORM ops.model_log_state(ws);
 END IF;
 RETURN jsonb_build_object('admitted',reason IS NULL,'reason',reason,'attempt_id',attempt,'reserved',CASE WHEN reason IS NULL THEN amount ELSE 0 END);
END $$;

-- Functions are intentionally not granted here; S owns runtime grants (0019).
RESET ROLE;
