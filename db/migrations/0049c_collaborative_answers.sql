-- B-collab2: typed full-Ask replays and independently checked statistics-gap consent.
SET LOCAL ROLE data_owner;
ALTER TABLE conv.ask_patch DROP CONSTRAINT ask_patch_patch_format_check;
ALTER TABLE conv.ask_patch ADD CONSTRAINT ask_patch_patch_format_check
 CHECK(patch_format IN ('ask-field-merge/1','ask-replay/1'));
ALTER TABLE conv.web_offer ADD COLUMN statistics_gap jsonb
 CHECK(statistics_gap IS NULL OR (jsonb_typeof(statistics_gap)='object'
 AND statistics_gap->>'version'='statistics-gap-admission/1'));

CREATE FUNCTION conv._statistics_gap_uncovered(c jsonb,g jsonb) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cat jsonb; primary_binding jsonb; b jsonb; series_ids jsonb; covered boolean; expected integer; first_date date; last_date date;
BEGIN
 IF g->>'version' IS DISTINCT FROM 'statistics-gap-admission/1' OR g->>'frequency' NOT IN ('A','Q','M')
 OR jsonb_typeof(g->'periods') IS DISTINCT FROM 'array' OR jsonb_array_length(g->'periods') NOT BETWEEN 1 AND 1200
 OR g->>'metric_id' IS NULL OR g->>'geo' IS NULL OR g->>'binding_id' IS NULL THEN RETURN false; END IF;
 first_date:=lower(stats.period_range(g->>'period_from')); last_date:=lower(stats.period_range(g->>'period_to'));
 SELECT count(*) INTO expected FROM generate_series(first_date::timestamp,last_date::timestamp,
  CASE g->>'frequency' WHEN 'A' THEN interval '1 year' WHEN 'Q' THEN interval '3 months' ELSE interval '1 month' END);
 IF expected<>jsonb_array_length(g->'periods') OR expected<>(SELECT count(DISTINCT p) FROM jsonb_array_elements_text(g->'periods') p)
 OR EXISTS(SELECT FROM jsonb_array_elements_text(g->'periods') p WHERE lower(stats.period_range(p))<first_date
   OR lower(stats.period_range(p))>last_date OR length(p)<>CASE g->>'frequency' WHEN 'A' THEN 4 WHEN 'Q' THEN 7 ELSE 7 END)
 THEN RETURN false; END IF;
 -- Private bounded metadata read. No source access is granted to web executors.
 cat:=serve._ask_catalogue_one(c,jsonb_build_object('metric_id',g->'metric_id','geos',jsonb_build_array(g->'geo'),
  'frequency',g->'frequency','period_from',g->'period_from','period_to',g->'period_to','publisher_id',null));
 SELECT value INTO primary_binding FROM jsonb_array_elements(cat->'bindings') WHERE value->>'binding_key'=g->>'binding_id'
  AND value->>'status'='accepted' AND value->>'frequency'=g->>'frequency';
 IF primary_binding IS NULL THEN RETURN false; END IF;
 FOR b IN SELECT value FROM jsonb_array_elements(cat->'bindings') WHERE value->>'status'='accepted'
  AND value->>'frequency'=g->>'frequency' AND value->'metric_id'=primary_binding->'metric_id' LOOP
  SELECT coalesce(jsonb_agg(s->'id'),'[]') INTO series_ids FROM jsonb_array_elements(cat->'series') s
   WHERE s->'dataset_id'=b->'dataset_id' AND s->>'frequency'=b->>'frequency' AND (s->'dimensions') @> (b->'native_filter')
   AND s->'dimensions'->>(b->'dimension_map'->>'geo')=g->>'geo';
  IF b->>'binding_key'=g->>'binding_id' THEN
   IF EXISTS(SELECT FROM jsonb_array_elements(cat->'observations') o WHERE series_ids @> jsonb_build_array(o->'series_id')
     AND (g->'periods') ? (o->>'period_key') AND o->'has_value'='true'::jsonb AND NOT (o->'cell_flags') ? 'partial') THEN RETURN false; END IF;
  ELSIF jsonb_array_length(series_ids)=1 THEN
   SELECT NOT EXISTS(SELECT FROM jsonb_array_elements_text(g->'periods') p WHERE NOT EXISTS(
    SELECT FROM jsonb_array_elements(cat->'observations') o WHERE series_ids @> jsonb_build_array(o->'series_id')
    AND o->>'period_key'=p AND o->'has_value'='true'::jsonb AND NOT (o->'cell_flags') ? 'partial')) INTO covered;
   IF covered THEN RETURN false; END IF;
  END IF;
 END LOOP;
 RETURN true;
END $$;
REVOKE ALL ON FUNCTION conv._statistics_gap_uncovered(jsonb,jsonb) FROM PUBLIC;

CREATE OR REPLACE FUNCTION conv.ask_action_put(c jsonb,req jsonb,patched jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r conv.run_control; stored jsonb; off jsonb; receipt conv.ask_action;
BEGIN
 PERFORM conv._ask_scope(c,(req->>'report_id')::uuid);
 stored:=conv.ask_get(c,(req->>'report_id')::uuid,req->'action'->'stored_ask_ref');
 r:=conv._stream_lock(c);
 IF r.request IS DISTINCT FROM req OR r.request_hash<>serve._digest(req) OR req->>'client_request_id' IS DISTINCT FROM c->>'idempotency_key' THEN
 RAISE EXCEPTION 'request differs' USING ERRCODE='RA003'; END IF;
 IF NOT r.active OR r.deadline_at<=clock_timestamp() OR r.heartbeat_at<clock_timestamp()-interval '15 seconds' THEN
 RAISE EXCEPTION 'producer ended' USING ERRCODE='RA005'; END IF;
 SELECT value INTO off FROM jsonb_array_elements(stored->'offers') WHERE value->>'patch_id'=req->'action'->>'patch_ref';
 IF off IS NULL THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='RA001'; END IF;
 IF stored->'current_version'<>stored->'version' THEN RAISE EXCEPTION 'stale' USING ERRCODE='RA002'; END IF;
 IF patched IS DISTINCT FROM (CASE WHEN off->>'patch_format'='ask-replay/1' THEN off->'patch' ELSE conv._ask_merge(stored->'ask',off->'patch') END) THEN RAISE EXCEPTION 'invalid merge' USING ERRCODE='22023'; END IF;
 INSERT INTO conv.ask_action(workspace_id,conversation_id,user_id,client_request_id,request_hash,ask_id,version,patch_id,run_id,patched_ask)
 VALUES(r.workspace_id,r.conversation_id,(c->>'user_id')::uuid,req->>'client_request_id',r.request_hash,(stored->>'ask_id')::uuid,(stored->>'version')::bigint,
 (off->>'patch_id')::uuid,r.run_id,patched) ON CONFLICT DO NOTHING;
 SELECT * INTO receipt FROM conv.ask_action WHERE workspace_id=r.workspace_id AND conversation_id=r.conversation_id
 AND user_id=(c->>'user_id')::uuid AND client_request_id=req->>'client_request_id';
 IF receipt.run_id<>r.run_id OR receipt.request_hash<>r.request_hash OR receipt.patched_ask<>patched THEN RAISE EXCEPTION 'request differs' USING ERRCODE='RA003'; END IF;
 RETURN to_jsonb(receipt);
END $$;

CREATE OR REPLACE FUNCTION conv.web_offer_put(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r conv.web_offer; report uuid; policy jsonb;
BEGIN
 IF p->'numbers_checked' IS DISTINCT FROM 'true'::jsonb THEN RETURN NULL; END IF;
 IF p->>'admission_kind'='statistics_gap' THEN
  IF p ? 'retrieval_ok' OR p ? 'passage_count' OR NOT conv._statistics_gap_uncovered(c,p->'statistics_gap')
   OR NOT EXISTS(SELECT FROM jsonb_array_elements(p->'answer'->'coverage') x WHERE
    x->'gap'->>'metric_id'=p->'statistics_gap'->>'metric_id' AND x->'gap'->>'geo'=p->'statistics_gap'->>'geo'
    AND x->'gap'->>'binding_id'=p->'statistics_gap'->>'binding_id' AND x->'gap'->>'frequency'=p->'statistics_gap'->>'frequency'
    AND NOT EXISTS(SELECT FROM jsonb_array_elements_text(p->'statistics_gap'->'periods') period WHERE NOT EXISTS(
     SELECT FROM jsonb_array_elements(x->'gap'->'cells') cell WHERE cell->>'period'=period))) THEN RETURN NULL; END IF;
 ELSE
  IF p->'retrieval_ok' IS DISTINCT FROM 'true'::jsonb OR p->'passage_count' IS DISTINCT FROM '0'::jsonb
   OR p->>'coverage_state' NOT IN ('not_covered','not_observed') THEN RETURN NULL; END IF;
 END IF;
 PERFORM serve._context(c);
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 IF p->>'source_run_id' IS DISTINCT FROM c->>'agent_run_id' THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='42501'; END IF;
 SELECT report_id INTO report FROM conv.conversation WHERE id=(c->>'conversation_id')::uuid;
 policy:=ops._web_policy();
 IF policy IS NULL THEN RETURN NULL; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(p->>'source_run_id',0));
 SELECT * INTO r FROM conv.web_offer WHERE workspace_id=(c->>'workspace_id')::uuid AND source_run_id=(p->>'source_run_id')::uuid;
 IF FOUND THEN
  IF r.answer_hash<>serve._digest((p->'answer')-'next_actions') OR r.query<>p->'query' OR r.statistics_gap IS DISTINCT FROM p->'statistics_gap' THEN RAISE EXCEPTION 'offer differs' USING ERRCODE='40001'; END IF;
 ELSE
  INSERT INTO conv.web_offer(workspace_id,conversation_id,report_id,source_run_id,answer_hash,query,policy_sha256,offer_id,statistics_gap)
  VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,report,(p->>'source_run_id')::uuid,
   serve._digest((p->'answer')-'next_actions'),p->'query',serve._digest(policy),coalesce((p->>'offer_id')::uuid,gen_random_uuid()),p->'statistics_gap') RETURNING * INTO r;
 END IF;
 RETURN to_jsonb(r)-ARRAY['workspace_id','conversation_id','report_id','created_at'];
END $$;

CREATE OR REPLACE FUNCTION ops.web_reserve(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE o conv.web_offer; e ops.external_call; policy jsonb; budget jsonb; request_hash text; provider_name text; limits jsonb; fresh_context jsonb;
BEGIN
 PERFORM conv._web_scope(c,p);
 IF p->>'workspace_id' IS DISTINCT FROM c->>'workspace_id' OR p->>'user_id' IS DISTINCT FROM c->>'user_id' THEN
  RAISE EXCEPTION 'unavailable' USING ERRCODE='42501'; END IF;
 -- The deadline is transport metadata, not part of the user's retry identity.
 request_hash:=serve._digest(p-'deadline_at');
 PERFORM pg_advisory_xact_lock(hashtextextended('web-policy',0));
 policy:=ops._web_policy();
 SELECT * INTO e FROM ops.external_call WHERE workspace_id=(c->>'workspace_id')::uuid AND client_request_id=(p->>'client_request_id')::uuid;
 IF FOUND THEN
  IF e.request_hash<>request_hash THEN RAISE EXCEPTION 'request differs' USING ERRCODE='40001'; END IF;
  RETURN ops._web_receipt(e.workspace_id,e.attempt_id)||jsonb_build_object('dispatch',false);
 END IF;
 SELECT * INTO o FROM conv.web_offer WHERE workspace_id=(c->>'workspace_id')::uuid AND offer_id=(p->>'offer_id')::uuid
  AND conversation_id=(p->>'conversation_id')::uuid AND report_id=(p->>'report_id')::uuid;
 IF NOT FOUND THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='42501'; END IF;
 IF o.offer_version<>(p->>'offer_version')::integer THEN RAISE EXCEPTION 'stale version' USING ERRCODE='40001'; END IF;
 SELECT * INTO e FROM ops.external_call WHERE workspace_id=o.workspace_id AND offer_id=o.offer_id AND offer_version=o.offer_version;
 IF FOUND THEN RETURN ops._web_receipt(e.workspace_id,e.attempt_id)||jsonb_build_object('dispatch',false); END IF;
 IF policy IS NULL OR o.policy_sha256<>serve._digest(policy) THEN RAISE EXCEPTION 'stale policy' USING ERRCODE='40001'; END IF;
 IF (p->>'deadline_at')::timestamptz<=clock_timestamp() OR (p->>'deadline_at')::timestamptz>clock_timestamp()+interval '21 seconds' THEN
  RAISE EXCEPTION 'deadline reached' USING ERRCODE='57014'; END IF;
 IF NOT EXISTS(SELECT FROM conv.stream_event WHERE workspace_id=o.workspace_id AND run_id=o.source_run_id
  AND event->>'type'='data-answer' AND serve._digest((event->'data')-'next_actions')=o.answer_hash
  AND event->'data'->'next_actions' @> jsonb_build_array(jsonb_build_object('kind','search_web','ref',o.offer_id::text))) THEN
  RAISE EXCEPTION 'parent answer unavailable' USING ERRCODE='42501'; END IF;
 IF o.statistics_gap IS NOT NULL THEN
  SELECT context||jsonb_build_object('source_asof',clock_timestamp(),'system_asof',clock_timestamp())
   INTO fresh_context FROM conv.run_control WHERE workspace_id=o.workspace_id AND run_id=o.source_run_id;
  IF fresh_context IS NULL OR o.created_at<clock_timestamp()-interval '7 days'
   OR NOT conv._statistics_gap_uncovered(fresh_context,o.statistics_gap) THEN
   RAISE EXCEPTION 'statistics gap changed; refresh the original reading' USING ERRCODE='40001'; END IF;
 END IF;
 provider_name:=policy->>'provider'; limits:=policy->'providers'->provider_name;
 IF provider_name IS NULL OR limits IS NULL THEN RAISE EXCEPTION 'policy upgrade required' USING ERRCODE='40001'; END IF;
 budget:=ops._web_budget(o.workspace_id,o.conversation_id,policy);
 IF EXISTS(SELECT FROM ops.external_call x WHERE x.campaign_id=policy->>'campaign_id' AND x.provider=provider_name
  AND (ops._web_receipt(x.workspace_id,x.attempt_id)->'usage'->>'reported_credits')::integer>x.reserved_credits) THEN
  RAISE EXCEPTION 'provider cost changed' USING ERRCODE='54000'; END IF;
 IF (budget->>'session_remaining')::integer<1 OR (budget->>'campaign_searches_remaining')::integer<1
  OR (budget->>'campaign_remaining')::integer<(limits->>'call_credits')::integer THEN
  RAISE EXCEPTION 'budget reached' USING ERRCODE='54000'; END IF;
 IF EXISTS(SELECT FROM ops.external_call x WHERE campaign_id=policy->>'campaign_id' AND NOT EXISTS(
  SELECT FROM ops.external_call_result y WHERE y.workspace_id=x.workspace_id AND y.attempt_id=x.attempt_id)) THEN
  RAISE EXCEPTION 'search already running' USING ERRCODE='55P03'; END IF;
 INSERT INTO ops.external_call(workspace_id,conversation_id,offer_id,offer_version,client_request_id,request_hash,campaign_id,provider,reserved_credits)
 VALUES(o.workspace_id,o.conversation_id,o.offer_id,o.offer_version,(p->>'client_request_id')::uuid,request_hash,policy->>'campaign_id',provider_name,(limits->>'call_credits')::integer) RETURNING * INTO e;
 RETURN ops._web_receipt(e.workspace_id,e.attempt_id)||jsonb_build_object('dispatch',true,'query',o.query,'provider',provider_name,'provider_config',limits);
END $$;

CREATE OR REPLACE FUNCTION conv.web_search_read(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE o conv.web_offer; policy jsonb; budget jsonb; attempts jsonb; keeps jsonb;
BEGIN
 PERFORM conv._web_scope(c,p);
 SELECT * INTO o FROM conv.web_offer WHERE workspace_id=(c->>'workspace_id')::uuid AND offer_id=(p->>'offer_id')::uuid
  AND conversation_id=(p->>'conversation_id')::uuid AND report_id=(p->>'report_id')::uuid;
 IF NOT FOUND THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='42501'; END IF;
 -- Display the offer's frozen policy, not a later provider selected by an operator.
 SELECT params INTO policy FROM ops.admin_action WHERE action='web_search_policy'
  AND serve._digest(params)=o.policy_sha256 ORDER BY at DESC,id DESC LIMIT 1;
 budget:=ops._web_budget(o.workspace_id,o.conversation_id,policy);
 SELECT coalesce(jsonb_agg(ops._web_receipt(e.workspace_id,e.attempt_id) ORDER BY e.dispatch_commit_at),'[]') INTO attempts
 FROM ops.external_call e WHERE e.workspace_id=o.workspace_id AND e.offer_id=o.offer_id;
 SELECT coalesce(jsonb_agg(jsonb_build_object('keep_id',k.keep_id,'lead_id',k.lead_id,'state',k.state,'fetch_request_id',k.fetch_request_id,'error',null)),'[]') INTO keeps
 FROM acq.web_keep k JOIN conv.web_lead l USING(workspace_id,conversation_id,lead_id)
 JOIN ops.external_call e USING(workspace_id,conversation_id,attempt_id) WHERE e.workspace_id=o.workspace_id AND e.offer_id=o.offer_id;
 RETURN jsonb_build_object('offer',to_jsonb(o)-ARRAY['workspace_id','conversation_id','report_id','created_at','statistics_gap'],'attempts',attempts,'budget',budget,'keeps',keeps,
  'availability',CASE WHEN policy IS DISTINCT FROM ops._web_policy() OR policy->>'provider' IS NULL THEN 'unavailable'
  WHEN (budget->>'session_remaining')::integer=0 OR (budget->>'campaign_searches_remaining')::integer=0
   OR (budget->>'campaign_remaining')::integer<(budget->>'call_credits')::integer THEN 'budget_reached' ELSE 'available' END);
END $$;
RESET ROLE;
