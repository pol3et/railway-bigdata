-- Separate free request ceilings from paid credit reservations. Existing calls
-- retain their Tavily identity. No change to offer/Keep authority or data grants.
SET LOCAL ROLE data_owner;
ALTER TABLE ops.external_call ADD COLUMN provider text NOT NULL DEFAULT 'tavily' CHECK(provider IN ('tavily','duckduckgo'));
ALTER TABLE ops.external_call DROP CONSTRAINT external_call_reserved_credits_check;
ALTER TABLE ops.external_call ADD CONSTRAINT external_call_provider_cost_check
 CHECK((provider='tavily' AND reserved_credits=2) OR (provider='duckduckgo' AND reserved_credits=0));
CREATE INDEX external_call_provider_campaign ON ops.external_call(campaign_id,provider,workspace_id,conversation_id);

CREATE OR REPLACE FUNCTION ops.web_policy_set(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE provider_name text; limits jsonb; fields text[]; field_name text;
BEGIN
 PERFORM serve._context(jsonb_build_object('workspace_id',c->'workspace_id','user_id',c->'user_id'),false);
 PERFORM serve._keys(p,ARRAY['campaign_id','provider','providers','concurrency'],ARRAY['campaign_id','provider','providers','concurrency']);
 IF jsonb_typeof(p->'campaign_id')<>'string' OR length(p->>'campaign_id') NOT BETWEEN 1 AND 100
 OR p->>'provider' NOT IN ('duckduckgo','tavily') OR p->'concurrency'<>'1'::jsonb THEN
  RAISE EXCEPTION 'invalid web policy' USING ERRCODE='22023'; END IF;
 PERFORM serve._keys(p->'providers',ARRAY['tavily','duckduckgo'],ARRAY['tavily','duckduckgo']);
 FOR provider_name IN SELECT unnest(ARRAY['tavily','duckduckgo']) LOOP
  limits:=p->'providers'->provider_name;
  fields:=ARRAY['session_searches','campaign_searches','campaign_credits','call_credits'];
  IF provider_name='duckduckgo' THEN fields:=fields||ARRAY['timeout_s','backoff_s','max_attempts']; END IF;
  PERFORM serve._keys(limits,fields,fields);
  FOREACH field_name IN ARRAY fields LOOP
   IF jsonb_typeof(limits->field_name)<>'number' OR (limits->>field_name)::numeric<>trunc((limits->>field_name)::numeric)
    OR (limits->>field_name)::numeric NOT BETWEEN 0 AND 1000000 THEN
    RAISE EXCEPTION 'invalid provider limits' USING ERRCODE='22023'; END IF;
  END LOOP;
  IF (limits->>'session_searches')::integer<1 OR (limits->>'campaign_searches')::integer<1 THEN
   RAISE EXCEPTION 'invalid search limit' USING ERRCODE='22023'; END IF;
  IF provider_name='tavily' AND (limits->'call_credits'<>'2'::jsonb OR (limits->>'campaign_credits')::integer<2) THEN
   RAISE EXCEPTION 'invalid paid limit' USING ERRCODE='22023'; END IF;
  IF provider_name='duckduckgo' AND (limits->'call_credits'<>'0'::jsonb OR limits->'campaign_credits'<>'0'::jsonb
    OR (limits->>'timeout_s')::integer NOT BETWEEN 1 AND 10
    OR (limits->>'backoff_s')::integer NOT BETWEEN 1 AND 5
    OR (limits->>'max_attempts')::integer NOT BETWEEN 1 AND 2) THEN
   RAISE EXCEPTION 'invalid free limit' USING ERRCODE='22023'; END IF;
 END LOOP;
 PERFORM pg_advisory_xact_lock(hashtextextended('web-policy',0));
 IF ops._web_policy() IS DISTINCT FROM p THEN
  INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
  VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,'web_search_policy','external_search',p->>'campaign_id',gen_random_uuid(),p,'{}');
 END IF;
 RETURN jsonb_build_object('policy_sha256',serve._digest(p));
END $$;

CREATE OR REPLACE FUNCTION ops._web_receipt(w uuid,a uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce((SELECT receipt FROM ops.external_call_result WHERE workspace_id=w AND attempt_id=a ORDER BY revision DESC LIMIT 1),
  (SELECT jsonb_build_object('attempt_id',a,'status','running','leads','[]'::jsonb,'error',null,'usage',jsonb_build_object(
   'reserved_credits',e.reserved_credits,'reported_credits',CASE WHEN e.provider='duckduckgo' THEN 0 ELSE null END,
   'usage_known',e.provider='duckduckgo','latency_ms',0,'provider_result_count',null,'result_count',0,'rejected_count',0))
   FROM ops.external_call e WHERE e.workspace_id=w AND e.attempt_id=a))
$$;

CREATE OR REPLACE FUNCTION ops._web_budget(w uuid,cid uuid,policy jsonb) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 -- Old saved offers remain readable, but web_reserve requires the new policy.
 WITH config AS (SELECT coalesce(policy->'providers'->(policy->>'provider'),policy) limits),
 calls AS (SELECT e.*,ops._web_receipt(e.workspace_id,e.attempt_id) r FROM ops.external_call e
  WHERE campaign_id=policy->>'campaign_id' AND provider=coalesce(policy->>'provider','tavily'))
 SELECT jsonb_build_object(
  'provider',coalesce(policy->>'provider','tavily'),'call_credits',(limits->>'call_credits')::integer,
  'session_remaining',greatest(0,(limits->>'session_searches')::integer-(SELECT count(*) FROM calls WHERE workspace_id=w AND conversation_id=cid)),
  'campaign_searches_remaining',greatest(0,coalesce((limits->>'campaign_searches')::integer,(limits->>'campaign_credits')::integer/2)-(SELECT count(*) FROM calls)),
  'campaign_remaining',greatest(0,(limits->>'campaign_credits')::integer-coalesce((SELECT sum(coalesce((r->'usage'->>'reported_credits')::integer,reserved_credits)) FROM calls),0)),
  'reserved_credits',coalesce((SELECT sum(CASE WHEN (r->'usage'->>'reported_credits') IS NULL THEN reserved_credits ELSE 0 END) FROM calls),0))
 FROM config
$$;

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
 RETURN jsonb_build_object('offer',to_jsonb(o)-ARRAY['workspace_id','conversation_id','report_id','created_at'],'attempts',attempts,'budget',budget,'keeps',keeps,
  'availability',CASE WHEN policy IS DISTINCT FROM ops._web_policy() OR policy->>'provider' IS NULL THEN 'unavailable'
  WHEN (budget->>'session_remaining')::integer=0 OR (budget->>'campaign_searches_remaining')::integer=0
   OR (budget->>'campaign_remaining')::integer<(budget->>'call_credits')::integer THEN 'budget_reached' ELSE 'available' END);
END $$;

CREATE OR REPLACE FUNCTION ops.web_reserve(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE o conv.web_offer; e ops.external_call; policy jsonb; budget jsonb; request_hash text; provider_name text; limits jsonb;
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

CREATE OR REPLACE FUNCTION ops._web_settle(c jsonb,p jsonb,correction boolean) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE e ops.external_call; o conv.web_offer; r jsonb; old jsonb; lead jsonb; revision integer; credits integer;
BEGIN
 -- Settlement can increase known cost. Serialize it with admission so a newly
 -- reported overrun cannot race a reservation reading the previous allowance.
 PERFORM pg_advisory_xact_lock(hashtextextended('web-policy',0));
 SELECT * INTO e FROM ops.external_call WHERE workspace_id=(c->>'workspace_id')::uuid AND attempt_id=(p->>'attempt_id')::uuid;
 SELECT * INTO o FROM conv.web_offer WHERE workspace_id=e.workspace_id AND offer_id=e.offer_id;
 PERFORM conv._web_scope(c,jsonb_build_object('conversation_id',e.conversation_id,'report_id',o.report_id));
 PERFORM pg_advisory_xact_lock(hashtextextended(e.attempt_id::text,0));
 credits:=(p->>'reported_credits')::integer;
 IF e.provider='duckduckgo' AND credits IS DISTINCT FROM 0 THEN
  RAISE EXCEPTION 'free provider charge must be zero' USING ERRCODE='22023'; END IF;
 IF credits<0 OR p->>'status' NOT IN ('ok','empty','partial','blocked','cancelled','timeout','provider_error','usage_unknown')
 OR jsonb_typeof(p->'leads')<>'array' OR jsonb_array_length(p->'leads')>5
 OR (p->>'latency_ms')::integer<0 OR (p->>'rejected_count')::integer<0 THEN RAISE EXCEPTION 'invalid settlement' USING ERRCODE='22023'; END IF;
 r:=jsonb_build_object('attempt_id',e.attempt_id,'status',p->'status','leads',p->'leads','error',p->'error','usage',jsonb_build_object(
  'reserved_credits',e.reserved_credits,'reported_credits',credits,'usage_known',credits IS NOT NULL,'latency_ms',p->'latency_ms',
  'provider_result_count',p->'provider_result_count','result_count',jsonb_array_length(p->'leads'),'rejected_count',p->'rejected_count'));
 SELECT receipt,rr.revision INTO old,revision FROM ops.external_call_result rr WHERE workspace_id=e.workspace_id AND attempt_id=e.attempt_id ORDER BY rr.revision DESC LIMIT 1;
 IF FOUND AND NOT correction THEN
  IF old<>r THEN RAISE EXCEPTION 'settlement differs' USING ERRCODE='40001'; END IF;
  RETURN old;
 END IF;
 IF correction AND (credits IS NULL OR length(p->>'provider_request_id')<1) THEN RAISE EXCEPTION 'receipt required' USING ERRCODE='22023'; END IF;
 FOR lead IN SELECT value FROM jsonb_array_elements(p->'leads') LOOP
  IF lead->'untrusted' IS DISTINCT FROM 'true'::jsonb OR length(lead->>'url') NOT BETWEEN 1 AND 2048 THEN
   RAISE EXCEPTION 'invalid lead' USING ERRCODE='22023'; END IF;
  INSERT INTO conv.web_lead(workspace_id,conversation_id,attempt_id,lead_id,lead)
  VALUES(e.workspace_id,e.conversation_id,e.attempt_id,(lead->>'lead_id')::uuid,lead) ON CONFLICT DO NOTHING;
 END LOOP;
 INSERT INTO ops.external_call_result(workspace_id,attempt_id,revision,receipt,provider_request_id) VALUES(e.workspace_id,e.attempt_id,coalesce(revision,0)+1,r,left(p->>'provider_request_id',200));
 RETURN r;
END $$;
RESET ROLE;

