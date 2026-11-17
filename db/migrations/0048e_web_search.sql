-- Explicit web actions. Reservations and receipts are append-only; no source grants.
DO $$ BEGIN
 IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='rail_web_executor') THEN
  CREATE ROLE rail_web_executor NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
 END IF;
END $$;
SET LOCAL ROLE data_owner;
CREATE TABLE conv.web_offer (
 workspace_id uuid NOT NULL, conversation_id uuid NOT NULL, report_id uuid NOT NULL,
 offer_id uuid NOT NULL DEFAULT gen_random_uuid(), offer_version integer NOT NULL DEFAULT 1 CHECK(offer_version>0),
 source_run_id uuid NOT NULL, answer_hash text NOT NULL, query jsonb NOT NULL, policy_sha256 text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(workspace_id,offer_id), UNIQUE(workspace_id,source_run_id),
 UNIQUE(workspace_id,conversation_id,offer_id),
 FOREIGN KEY(workspace_id,conversation_id,source_run_id) REFERENCES conv.agent_run(workspace_id,conversation_id,id),
 FOREIGN KEY(workspace_id,report_id) REFERENCES serve.report(workspace_id,id)
);
CREATE TABLE ops.external_call (
 workspace_id uuid NOT NULL, conversation_id uuid NOT NULL, offer_id uuid NOT NULL,
 attempt_id uuid NOT NULL DEFAULT gen_random_uuid(), offer_version integer NOT NULL,
 client_request_id uuid NOT NULL, request_hash text NOT NULL, campaign_id text NOT NULL,
 reserved_credits integer NOT NULL CHECK(reserved_credits=2),
 dispatch_commit_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(workspace_id,attempt_id), UNIQUE(workspace_id,client_request_id),
 UNIQUE(workspace_id,offer_id,offer_version), UNIQUE(workspace_id,conversation_id,attempt_id),
 FOREIGN KEY(workspace_id,conversation_id,offer_id) REFERENCES conv.web_offer(workspace_id,conversation_id,offer_id)
);
CREATE TABLE ops.external_call_result (
 workspace_id uuid NOT NULL, attempt_id uuid NOT NULL, revision integer NOT NULL CHECK(revision>0),
 receipt jsonb NOT NULL, provider_request_id text, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(workspace_id,attempt_id,revision),
 FOREIGN KEY(workspace_id,attempt_id) REFERENCES ops.external_call(workspace_id,attempt_id)
);
CREATE TABLE conv.web_lead (
 workspace_id uuid NOT NULL, conversation_id uuid NOT NULL, attempt_id uuid NOT NULL, lead_id uuid NOT NULL,
 lead jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(workspace_id,lead_id), UNIQUE(workspace_id,conversation_id,lead_id),
 FOREIGN KEY(workspace_id,conversation_id,attempt_id) REFERENCES ops.external_call(workspace_id,conversation_id,attempt_id)
);
CREATE TABLE acq.web_keep (
 workspace_id uuid NOT NULL, conversation_id uuid NOT NULL, lead_id uuid NOT NULL,
 keep_id uuid NOT NULL DEFAULT gen_random_uuid(), client_request_id uuid NOT NULL,
 state text NOT NULL DEFAULT 'pending_capture' CHECK(state='pending_capture'),
 fetch_request_id uuid, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(workspace_id,keep_id), UNIQUE(workspace_id,lead_id), UNIQUE(workspace_id,client_request_id),
 FOREIGN KEY(workspace_id,conversation_id,lead_id) REFERENCES conv.web_lead(workspace_id,conversation_id,lead_id)
);
DO $$ DECLARE t text; BEGIN
 FOREACH t IN ARRAY ARRAY['conv.web_offer','ops.external_call','ops.external_call_result','conv.web_lead','acq.web_keep'] LOOP
  EXECUTE format('CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON %s FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change()',t);
 END LOOP;
END $$;

CREATE FUNCTION ops._web_policy() RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT params FROM ops.admin_action WHERE action='web_search_policy' ORDER BY at DESC,id DESC LIMIT 1
$$;
CREATE FUNCTION ops.web_policy_set(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM serve._context(jsonb_build_object('workspace_id',c->'workspace_id','user_id',c->'user_id'),false);
 PERFORM serve._keys(p,ARRAY['campaign_id','session_searches','campaign_credits','call_credits','concurrency'],ARRAY['campaign_id','session_searches','campaign_credits','call_credits','concurrency']);
 IF length(p->>'campaign_id') NOT BETWEEN 1 AND 100 OR (p->>'session_searches')::integer<1
 OR (p->>'campaign_credits')::integer<2 OR p->'call_credits'<>'2'::jsonb OR p->'concurrency'<>'1'::jsonb THEN
  RAISE EXCEPTION 'invalid web policy' USING ERRCODE='22023'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('web-policy',0));
 IF ops._web_policy() IS DISTINCT FROM p THEN
  INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
  VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,'web_search_policy','external_search',p->>'campaign_id',gen_random_uuid(),p,'{}');
 END IF;
 RETURN jsonb_build_object('policy_sha256',serve._digest(p));
END $$;
CREATE FUNCTION conv._web_scope(c jsonb,p jsonb) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM conv._stream_scope(jsonb_build_object('workspace_id',c->'workspace_id','user_id',c->'user_id'),(p->>'conversation_id')::uuid);
 IF NOT EXISTS(SELECT FROM conv.conversation WHERE workspace_id=(c->>'workspace_id')::uuid
  AND id=(p->>'conversation_id')::uuid AND report_id=(p->>'report_id')::uuid) THEN
  RAISE EXCEPTION 'unavailable' USING ERRCODE='42501'; END IF;
END $$;
CREATE FUNCTION conv.web_offer_put(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r conv.web_offer; report uuid; policy jsonb;
BEGIN
 IF p->'numbers_checked' IS DISTINCT FROM 'true'::jsonb OR p->'retrieval_ok' IS DISTINCT FROM 'true'::jsonb
 OR p->'passage_count' IS DISTINCT FROM '0'::jsonb OR p->>'coverage_state' NOT IN ('not_covered','not_observed') THEN RETURN NULL; END IF;
 PERFORM serve._context(c);
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 IF p->>'source_run_id' IS DISTINCT FROM c->>'agent_run_id' THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='42501'; END IF;
 SELECT report_id INTO report FROM conv.conversation WHERE id=(c->>'conversation_id')::uuid;
 policy:=ops._web_policy();
 IF policy IS NULL THEN RETURN NULL; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(p->>'source_run_id',0));
 SELECT * INTO r FROM conv.web_offer WHERE workspace_id=(c->>'workspace_id')::uuid AND source_run_id=(p->>'source_run_id')::uuid;
 IF FOUND THEN
  IF r.answer_hash<>serve._digest((p->'answer')-'next_actions') OR r.query<>p->'query' THEN RAISE EXCEPTION 'offer differs' USING ERRCODE='40001'; END IF;
 ELSE
  INSERT INTO conv.web_offer(workspace_id,conversation_id,report_id,source_run_id,answer_hash,query,policy_sha256)
  VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,report,(p->>'source_run_id')::uuid,
   serve._digest((p->'answer')-'next_actions'),p->'query',serve._digest(policy)) RETURNING * INTO r;
 END IF;
 RETURN to_jsonb(r)-ARRAY['workspace_id','conversation_id','report_id','created_at'];
END $$;
CREATE FUNCTION ops._web_receipt(w uuid,a uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce((SELECT receipt FROM ops.external_call_result WHERE workspace_id=w AND attempt_id=a ORDER BY revision DESC LIMIT 1),
  jsonb_build_object('attempt_id',a,'status','running','leads','[]'::jsonb,'error',null,'usage',jsonb_build_object(
   'reserved_credits',2,'reported_credits',null,'usage_known',false,'latency_ms',0,'provider_result_count',null,'result_count',0,'rejected_count',0)))
$$;
CREATE FUNCTION ops._web_budget(w uuid,cid uuid,policy jsonb) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 WITH calls AS (SELECT e.*, ops._web_receipt(e.workspace_id,e.attempt_id) r FROM ops.external_call e WHERE campaign_id=policy->>'campaign_id')
 SELECT jsonb_build_object('session_remaining',greatest(0,(policy->>'session_searches')::integer-(SELECT count(*) FROM calls WHERE workspace_id=w AND conversation_id=cid)),
  'campaign_remaining',greatest(0,(policy->>'campaign_credits')::integer-coalesce(sum(coalesce((r->'usage'->>'reported_credits')::integer,reserved_credits)),0)),
  'reserved_credits',coalesce(sum(CASE WHEN (r->'usage'->>'reported_credits') IS NULL THEN reserved_credits ELSE 0 END),0)) FROM calls
$$;
CREATE FUNCTION conv.web_search_read(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE o conv.web_offer; policy jsonb; budget jsonb; attempts jsonb; keeps jsonb;
BEGIN
 PERFORM conv._web_scope(c,p);
 SELECT * INTO o FROM conv.web_offer WHERE workspace_id=(c->>'workspace_id')::uuid AND offer_id=(p->>'offer_id')::uuid
  AND conversation_id=(p->>'conversation_id')::uuid AND report_id=(p->>'report_id')::uuid;
 IF NOT FOUND THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='42501'; END IF;
 policy:=ops._web_policy(); budget:=ops._web_budget(o.workspace_id,o.conversation_id,policy);
 SELECT coalesce(jsonb_agg(ops._web_receipt(e.workspace_id,e.attempt_id) ORDER BY e.dispatch_commit_at),'[]') INTO attempts
 FROM ops.external_call e WHERE e.workspace_id=o.workspace_id AND e.offer_id=o.offer_id;
 SELECT coalesce(jsonb_agg(jsonb_build_object('keep_id',k.keep_id,'lead_id',k.lead_id,'state',k.state,'fetch_request_id',k.fetch_request_id,'error',null)),'[]') INTO keeps
 FROM acq.web_keep k JOIN conv.web_lead l USING(workspace_id,conversation_id,lead_id)
 JOIN ops.external_call e USING(workspace_id,conversation_id,attempt_id) WHERE e.workspace_id=o.workspace_id AND e.offer_id=o.offer_id;
 RETURN jsonb_build_object('offer',to_jsonb(o)-ARRAY['workspace_id','conversation_id','report_id','created_at'],'attempts',attempts,'budget',budget,'keeps',keeps,
  'availability',CASE WHEN (budget->>'session_remaining')::integer=0 OR (budget->>'campaign_remaining')::integer<2 THEN 'budget_reached' ELSE 'available' END);
END $$;
CREATE FUNCTION ops.web_reserve(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE o conv.web_offer; e ops.external_call; policy jsonb; budget jsonb; request_hash text;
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
 budget:=ops._web_budget(o.workspace_id,o.conversation_id,policy);
 IF EXISTS(SELECT FROM ops.external_call x WHERE x.campaign_id=policy->>'campaign_id'
  AND (ops._web_receipt(x.workspace_id,x.attempt_id)->'usage'->>'reported_credits')::integer>x.reserved_credits) THEN
  RAISE EXCEPTION 'provider cost changed' USING ERRCODE='54000'; END IF;
 IF (budget->>'session_remaining')::integer<1 OR (budget->>'campaign_remaining')::integer<2 THEN
  RAISE EXCEPTION 'budget reached' USING ERRCODE='54000'; END IF;
 IF EXISTS(SELECT FROM ops.external_call x WHERE campaign_id=policy->>'campaign_id' AND NOT EXISTS(
  SELECT FROM ops.external_call_result y WHERE y.workspace_id=x.workspace_id AND y.attempt_id=x.attempt_id)) THEN
  RAISE EXCEPTION 'search already running' USING ERRCODE='55P03'; END IF;
 INSERT INTO ops.external_call(workspace_id,conversation_id,offer_id,offer_version,client_request_id,request_hash,campaign_id,reserved_credits)
 VALUES(o.workspace_id,o.conversation_id,o.offer_id,o.offer_version,(p->>'client_request_id')::uuid,request_hash,policy->>'campaign_id',2) RETURNING * INTO e;
 RETURN ops._web_receipt(e.workspace_id,e.attempt_id)||jsonb_build_object('dispatch',true,'query',o.query);
END $$;
CREATE FUNCTION ops._web_settle(c jsonb,p jsonb,correction boolean) RETURNS jsonb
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
CREATE FUNCTION ops.web_settle(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ SELECT ops._web_settle(c,p,false) $$;
CREATE FUNCTION ops.web_reconcile(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ SELECT ops._web_settle(c,p,true) $$;
CREATE FUNCTION acq.web_keep(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE k acq.web_keep; l conv.web_lead;
BEGIN
 PERFORM conv._web_scope(c,p);
 SELECT l1.* INTO l FROM conv.web_lead l1 JOIN ops.external_call e USING(workspace_id,conversation_id,attempt_id)
 JOIN conv.web_offer o USING(workspace_id,conversation_id,offer_id)
 WHERE l1.workspace_id=(c->>'workspace_id')::uuid AND l1.lead_id=(p->>'lead_id')::uuid
 AND l1.conversation_id=(p->>'conversation_id')::uuid AND o.report_id=(p->>'report_id')::uuid;
 IF NOT FOUND THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='42501'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('web-keep:'||l.workspace_id::text,0));
 SELECT * INTO k FROM acq.web_keep WHERE workspace_id=l.workspace_id AND client_request_id=(p->>'client_request_id')::uuid;
 IF FOUND AND k.lead_id<>l.lead_id THEN RAISE EXCEPTION 'request differs' USING ERRCODE='40001'; END IF;
 SELECT * INTO k FROM acq.web_keep WHERE workspace_id=l.workspace_id AND lead_id=l.lead_id;
 IF NOT FOUND THEN
  INSERT INTO acq.web_keep(workspace_id,conversation_id,lead_id,client_request_id)
  VALUES(l.workspace_id,l.conversation_id,l.lead_id,(p->>'client_request_id')::uuid) RETURNING * INTO k;
 END IF;
 RETURN jsonb_build_object('keep_id',k.keep_id,'state',k.state,'fetch_request_id',k.fetch_request_id,'error',null);
END $$;
REVOKE ALL ON FUNCTION ops.web_policy_set(jsonb,jsonb),conv.web_offer_put(jsonb,jsonb),conv.web_search_read(jsonb,jsonb),
 ops.web_reserve(jsonb,jsonb),ops.web_settle(jsonb,jsonb),ops.web_reconcile(jsonb,jsonb),acq.web_keep(jsonb,jsonb) FROM PUBLIC;
GRANT USAGE ON SCHEMA conv,ops TO rail_web_executor;
GRANT EXECUTE ON FUNCTION ops.web_reserve(jsonb,jsonb),ops.web_settle(jsonb,jsonb) TO rail_web_executor;
GRANT EXECUTE ON FUNCTION conv.web_offer_put(jsonb,jsonb) TO rail_agent_writer;
GRANT EXECUTE ON FUNCTION conv.web_search_read(jsonb,jsonb),acq.web_keep(jsonb,jsonb) TO app_rw;
GRANT EXECUTE ON FUNCTION ops.web_policy_set(jsonb,jsonb),ops.web_reconcile(jsonb,jsonb) TO admin_ops;
RESET ROLE;
DO $$ BEGIN EXECUTE format('GRANT CONNECT ON DATABASE %I TO rail_web_executor',current_database()); END $$;
