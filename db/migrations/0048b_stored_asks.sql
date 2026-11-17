-- ST: immutable answer-local Asks and offers, scoped receipts, no model admission.
SET LOCAL ROLE data_owner;
CREATE TABLE conv.ask_head (
 workspace_id uuid NOT NULL, conversation_id uuid NOT NULL, report_id uuid NOT NULL,
 ask_id uuid NOT NULL, current_version bigint NOT NULL CHECK(current_version>0),
 PRIMARY KEY(workspace_id,conversation_id,ask_id),
 FOREIGN KEY(workspace_id,conversation_id) REFERENCES conv.conversation(workspace_id,id),
 FOREIGN KEY(workspace_id,report_id) REFERENCES serve.report(workspace_id,id)
);
CREATE TABLE conv.ask_version (
 workspace_id uuid NOT NULL, conversation_id uuid NOT NULL, ask_id uuid NOT NULL,
 version bigint NOT NULL CHECK(version>0), origin_run_id uuid NOT NULL,
 parent_ref jsonb,
 parent_ask_id uuid GENERATED ALWAYS AS ((parent_ref->>'ask_id')::uuid) STORED,
 parent_version bigint GENERATED ALWAYS AS ((parent_ref->>'version')::bigint) STORED,
 mode text NOT NULL CHECK(mode IN ('answer','question')),
 ask jsonb NOT NULL CHECK(jsonb_typeof(ask)='object' AND octet_length(ask::text)<=65536),
 compile_context jsonb NOT NULL CHECK(jsonb_typeof(compile_context)='object'),
 pipeline_sha256 text NOT NULL CHECK(pipeline_sha256 ~ '^[0-9a-f]{64}$'),
 snapshot_sha256 text NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 rules_sha256 text NOT NULL CHECK(rules_sha256 ~ '^[0-9a-f]{64}$'),
 contract_digest text NOT NULL CHECK(contract_digest ~ '^[0-9a-f]{64}$'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(workspace_id,conversation_id,ask_id,version),
 FOREIGN KEY(workspace_id,conversation_id,ask_id) REFERENCES conv.ask_head(workspace_id,conversation_id,ask_id),
 FOREIGN KEY(workspace_id,conversation_id,origin_run_id) REFERENCES conv.agent_run(workspace_id,conversation_id,id),
 CHECK(parent_ref IS NULL OR (jsonb_typeof(parent_ref)='object' AND parent_ask_id IS NOT NULL AND parent_version>0)),
 FOREIGN KEY(workspace_id,conversation_id,parent_ask_id,parent_version) REFERENCES conv.ask_version(workspace_id,conversation_id,ask_id,version)
);
ALTER TABLE conv.ask_head ADD CONSTRAINT ask_current_version_fk
 FOREIGN KEY(workspace_id,conversation_id,ask_id,current_version)
 REFERENCES conv.ask_version(workspace_id,conversation_id,ask_id,version) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE conv.ask_patch (
 workspace_id uuid NOT NULL, conversation_id uuid NOT NULL, ask_id uuid NOT NULL,
 version bigint NOT NULL, patch_id uuid NOT NULL,
 kind text NOT NULL CHECK(kind IN ('undo','alternative','suggestion','question_option')),
 label text NOT NULL CHECK(length(label) BETWEEN 1 AND 2000),
 patch_format text NOT NULL CHECK(patch_format='ask-field-merge/1'),
 patch jsonb NOT NULL CHECK(jsonb_typeof(patch)='object' AND octet_length(patch::text)<=16384),
 validation text NOT NULL CHECK(validation IN ('compiled','needs_question')),
 proof jsonb NOT NULL CHECK(jsonb_typeof(proof)='array'),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK((validation='compiled' AND jsonb_array_length(proof)=1) OR
       (validation='needs_question' AND kind='undo' AND jsonb_array_length(proof) BETWEEN 2 AND 4)),
 PRIMARY KEY(workspace_id,conversation_id,ask_id,version,patch_id),
 FOREIGN KEY(workspace_id,conversation_id,ask_id,version) REFERENCES conv.ask_version(workspace_id,conversation_id,ask_id,version)
);
CREATE TABLE conv.ask_action (
 workspace_id uuid NOT NULL, conversation_id uuid NOT NULL, user_id uuid NOT NULL REFERENCES app.user_account(id),
 client_request_id text NOT NULL CHECK(length(client_request_id) BETWEEN 1 AND 120),
 request_hash text NOT NULL, ask_id uuid NOT NULL, version bigint NOT NULL, patch_id uuid NOT NULL,
 run_id uuid NOT NULL, patched_ask jsonb NOT NULL CHECK(jsonb_typeof(patched_ask)='object' AND octet_length(patched_ask::text)<=65536),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(workspace_id,conversation_id,user_id,client_request_id),
 UNIQUE(workspace_id,conversation_id,run_id),
 FOREIGN KEY(workspace_id,conversation_id,ask_id,version,patch_id) REFERENCES conv.ask_patch(workspace_id,conversation_id,ask_id,version,patch_id),
 FOREIGN KEY(workspace_id,conversation_id,run_id) REFERENCES conv.agent_run(workspace_id,conversation_id,id)
);
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON conv.ask_version FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON conv.ask_patch FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON conv.ask_action FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();

CREATE FUNCTION conv._ask_scope(c jsonb,report uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$ BEGIN
 PERFORM serve._context(c);
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 IF NOT EXISTS(SELECT FROM conv.conversation cv JOIN serve.report r ON r.workspace_id=cv.workspace_id AND r.id=cv.report_id
 WHERE cv.workspace_id=(c->>'workspace_id')::uuid AND cv.id=(c->>'conversation_id')::uuid
 AND r.id=report AND r.created_by=(c->>'user_id')::uuid) THEN
 RAISE EXCEPTION 'unavailable' USING ERRCODE='RA001'; END IF;
END $$;

CREATE FUNCTION conv.ask_get(c jsonb,report uuid,ref jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE h conv.ask_head; v conv.ask_version; offers jsonb; receipt jsonb;
BEGIN
 PERFORM conv._ask_scope(c,report);
 -- Same lock order as publication/admission. A replacement cannot race a check.
 PERFORM 1 FROM conv.conversation WHERE workspace_id=(c->>'workspace_id')::uuid AND id=(c->>'conversation_id')::uuid FOR UPDATE;
 PERFORM conv._ask_scope(c,report);
 SELECT * INTO h FROM conv.ask_head WHERE workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid
 AND report_id=report AND ask_id=(ref->>'ask_id')::uuid FOR SHARE;
 IF NOT FOUND THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='RA001'; END IF;
 SELECT * INTO v FROM conv.ask_version WHERE workspace_id=h.workspace_id AND conversation_id=h.conversation_id
 AND ask_id=h.ask_id AND version=(ref->>'version')::bigint;
 IF NOT FOUND THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='RA001'; END IF;
 SELECT coalesce(jsonb_agg(to_jsonb(p) ORDER BY p.patch_id),'[]') INTO offers FROM conv.ask_patch p
 WHERE workspace_id=h.workspace_id AND conversation_id=h.conversation_id AND ask_id=h.ask_id AND version=v.version;
 SELECT to_jsonb(a) INTO receipt FROM conv.ask_action a WHERE workspace_id=h.workspace_id AND conversation_id=h.conversation_id
 AND user_id=(c->>'user_id')::uuid AND client_request_id=c->>'idempotency_key' AND ask_id=h.ask_id AND version=v.version
 AND (c->>'agent_run_id' IS NULL OR run_id=(c->>'agent_run_id')::uuid);
 RETURN to_jsonb(v)||jsonb_build_object('stored_ask_ref',ref,'report_id',report,'current_version',h.current_version,'offers',offers,'receipt',receipt);
END $$;

CREATE FUNCTION conv.ask_put(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE aid uuid; ver bigint; old conv.ask_head; r conv.run_control; item jsonb; parent jsonb;
BEGIN
 PERFORM conv._ask_scope(c,(p->>'report_id')::uuid);
 PERFORM serve._keys(p,ARRAY['report_id','ask','compile_context','offers','parent_ref','replace_ref','mode','pipeline_sha256','snapshot_sha256','rules_sha256','contract_digest'],
 ARRAY['report_id','ask','compile_context','offers','mode','pipeline_sha256','snapshot_sha256','rules_sha256','contract_digest']);
 IF octet_length(p::text)>1048576 OR jsonb_typeof(p->'offers') IS DISTINCT FROM 'array' OR jsonb_array_length(p->'offers')>128
 OR p->'ask'->>'schema' IS DISTINCT FROM 'ask/2' THEN RAISE EXCEPTION 'invalid publication' USING ERRCODE='22023'; END IF;
 PERFORM 1 FROM conv.conversation WHERE workspace_id=(c->>'workspace_id')::uuid AND id=(c->>'conversation_id')::uuid FOR UPDATE;
 PERFORM conv._ask_scope(c,(p->>'report_id')::uuid);
 r:=conv._stream_lock(c);
 IF r.run_id IS NULL OR NOT r.active OR r.deadline_at<=clock_timestamp() OR r.heartbeat_at<clock_timestamp()-interval '15 seconds' THEN
 RAISE EXCEPTION 'producer ended' USING ERRCODE='RA005'; END IF;
 IF p->>'parent_ref' IS NOT NULL THEN parent:=conv.ask_get(c,(p->>'report_id')::uuid,p->'parent_ref'); END IF;
 IF p->>'replace_ref' IS NOT NULL THEN
  SELECT * INTO old FROM conv.ask_head WHERE workspace_id=r.workspace_id AND conversation_id=r.conversation_id
  AND ask_id=(p->'replace_ref'->>'ask_id')::uuid AND report_id=(p->>'report_id')::uuid FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='RA001'; END IF;
  IF old.current_version<>(p->'replace_ref'->>'version')::bigint THEN RAISE EXCEPTION 'stale' USING ERRCODE='RA002'; END IF;
  aid:=old.ask_id; ver:=old.current_version+1;
  UPDATE conv.ask_head SET current_version=ver WHERE workspace_id=r.workspace_id AND conversation_id=r.conversation_id AND ask_id=aid;
 ELSE
  aid:=gen_random_uuid(); ver:=1;
  INSERT INTO conv.ask_head VALUES(r.workspace_id,r.conversation_id,(p->>'report_id')::uuid,aid,ver);
 END IF;
 INSERT INTO conv.ask_version(workspace_id,conversation_id,ask_id,version,origin_run_id,parent_ref,mode,ask,compile_context,pipeline_sha256,snapshot_sha256,rules_sha256,contract_digest)
 VALUES(r.workspace_id,r.conversation_id,aid,ver,r.run_id,nullif(p->'parent_ref','null'),p->>'mode',p->'ask',p->'compile_context',p->>'pipeline_sha256',p->>'snapshot_sha256',p->>'rules_sha256',p->>'contract_digest');
 FOR item IN SELECT value FROM jsonb_array_elements(p->'offers') LOOP
  INSERT INTO conv.ask_patch(workspace_id,conversation_id,ask_id,version,patch_id,kind,label,patch_format,patch,validation,proof)
  VALUES(r.workspace_id,r.conversation_id,aid,ver,(item->>'patch_id')::uuid,item->>'kind',item->>'label',item->>'patch_format',item->'patch',item->>'validation',item->'proof');
 END LOOP;
 RETURN jsonb_build_object('ask_id',aid,'version',ver);
END $$;

CREATE FUNCTION conv._ask_merge(value jsonb,patch jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE k text; item jsonb; result jsonb:=value;
BEGIN
 FOR k,item IN SELECT * FROM jsonb_each(patch) LOOP
  result:=jsonb_set(result,ARRAY[k],CASE WHEN jsonb_typeof(item)='object' AND jsonb_typeof(result->k)='object'
    THEN conv._ask_merge(result->k,item) ELSE item END,true);
 END LOOP;
 RETURN result;
END $$;

CREATE FUNCTION conv.stream_admit_ask(c jsonb,req jsonb,deadline timestamptz) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE ctx jsonb; old conv.run_control; stored jsonb; off jsonb; receipt conv.ask_action; admitted jsonb; task uuid; nowtext text;
BEGIN
 PERFORM serve._keys(req,ARRAY['conversation_id','report_id','client_request_id','message','selection','answer_to','action'],ARRAY['conversation_id','report_id','client_request_id','selection','action']);
 IF req->'message' IS DISTINCT FROM 'null'::jsonb OR req->'answer_to' IS DISTINCT FROM 'null'::jsonb OR req->'selection'<>'[]'::jsonb
 OR length(req->>'client_request_id') NOT BETWEEN 1 AND 120 OR octet_length(req::text)>131072 THEN RAISE EXCEPTION 'invalid action' USING ERRCODE='22023'; END IF;
 PERFORM serve._keys(req->'action',ARRAY['kind','stored_ask_ref','patch_ref'],ARRAY['kind','stored_ask_ref','patch_ref']);
 PERFORM serve._keys(req->'action'->'stored_ask_ref',ARRAY['ask_id','version'],ARRAY['ask_id','version']);
 IF req->'action'->>'kind'<>'ask_patch' OR (req->'action'->'stored_ask_ref'->>'version')::bigint<1 THEN RAISE EXCEPTION 'invalid action' USING ERRCODE='22023'; END IF;
 ctx:=c||jsonb_build_object('conversation_id',req->'conversation_id');
 PERFORM conv._ask_scope(ctx,(req->>'report_id')::uuid);
 PERFORM 1 FROM conv.conversation WHERE workspace_id=(c->>'workspace_id')::uuid AND id=(req->>'conversation_id')::uuid FOR UPDATE;
 PERFORM conv._ask_scope(ctx,(req->>'report_id')::uuid);
 SELECT rc.* INTO old FROM conv.run_control rc JOIN conv.agent_run ar ON ar.id=rc.run_id
 WHERE rc.workspace_id=(c->>'workspace_id')::uuid AND rc.conversation_id=(req->>'conversation_id')::uuid AND ar.client_request_id=req->>'client_request_id';
 IF FOUND THEN
  IF old.request_hash<>serve._digest(req) THEN RAISE EXCEPTION 'request differs' USING ERRCODE='RA003'; END IF;
  SELECT * INTO receipt FROM conv.ask_action WHERE workspace_id=old.workspace_id AND conversation_id=old.conversation_id
  AND user_id=(c->>'user_id')::uuid AND client_request_id=req->>'client_request_id' AND run_id=old.run_id;
  IF NOT FOUND THEN RAISE EXCEPTION 'receipt missing' USING ERRCODE='RA001'; END IF;
  RETURN to_jsonb(old)||jsonb_build_object('replayed',true,'patched_ask',receipt.patched_ask);
 END IF;
 stored:=conv.ask_get(ctx,(req->>'report_id')::uuid,req->'action'->'stored_ask_ref');
 SELECT value INTO off FROM jsonb_array_elements(stored->'offers') WHERE value->>'patch_id'=req->'action'->>'patch_ref';
 IF off IS NULL THEN RAISE EXCEPTION 'unavailable' USING ERRCODE='RA001'; END IF;
 IF stored->'current_version'<>stored->'version' THEN RAISE EXCEPTION 'stale' USING ERRCODE='RA002'; END IF;
 IF stored->'ask'->>'schema' IS DISTINCT FROM 'ask/2' THEN RAISE EXCEPTION 'unsupported' USING ERRCODE='RA007'; END IF;
 IF EXISTS(SELECT FROM conv.agent_run WHERE workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(req->>'conversation_id')::uuid AND status='running') THEN
 RAISE EXCEPTION 'active turn' USING ERRCODE='RA004'; END IF;
 IF deadline<=clock_timestamp() THEN RAISE EXCEPTION 'expired' USING ERRCODE='RA006'; END IF;
 IF deadline>clock_timestamp()+interval '46 seconds' THEN RAISE EXCEPTION 'invalid deadline' USING ERRCODE='22023'; END IF;
 task:=gen_random_uuid(); nowtext:=to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"');
 ctx:=ctx||jsonb_build_object('agent_run_id',null,'tool_call_id',null,'task_id',task,'turn_id',task,'origin','chat',
 'base_version',null,'task',null,'idempotency_key',req->'client_request_id','source_asof',nowtext,'system_asof',nowtext);
 admitted:=conv.cli_admit(ctx,jsonb_build_object('role','user','parts',jsonb_build_array(jsonb_build_object('type','text','text',off->'label')),
 'selection',jsonb_build_object('items','[]'::jsonb),'client_request_id',req->'client_request_id'),req->>'client_request_id');
 ctx:=ctx||jsonb_build_object('agent_run_id',admitted->'run'->'id');
 INSERT INTO conv.run_control(workspace_id,conversation_id,run_id,request,request_hash,context,deadline_at)
 VALUES((ctx->>'workspace_id')::uuid,(ctx->>'conversation_id')::uuid,(ctx->>'agent_run_id')::uuid,req,serve._digest(req),ctx,deadline) RETURNING * INTO old;
 RETURN to_jsonb(old)||jsonb_build_object('replayed',false,'stored_ask',stored);
END $$;

CREATE FUNCTION conv.ask_action_put(c jsonb,req jsonb,patched jsonb) RETURNS jsonb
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
 IF patched IS DISTINCT FROM conv._ask_merge(stored->'ask',off->'patch') THEN RAISE EXCEPTION 'invalid merge' USING ERRCODE='22023'; END IF;
 INSERT INTO conv.ask_action(workspace_id,conversation_id,user_id,client_request_id,request_hash,ask_id,version,patch_id,run_id,patched_ask)
 VALUES(r.workspace_id,r.conversation_id,(c->>'user_id')::uuid,req->>'client_request_id',r.request_hash,(stored->>'ask_id')::uuid,(stored->>'version')::bigint,
 (off->>'patch_id')::uuid,r.run_id,patched) ON CONFLICT DO NOTHING;
 SELECT * INTO receipt FROM conv.ask_action WHERE workspace_id=r.workspace_id AND conversation_id=r.conversation_id
 AND user_id=(c->>'user_id')::uuid AND client_request_id=req->>'client_request_id';
 IF receipt.run_id<>r.run_id OR receipt.request_hash<>r.request_hash OR receipt.patched_ask<>patched THEN RAISE EXCEPTION 'request differs' USING ERRCODE='RA003'; END IF;
 RETURN to_jsonb(receipt);
END $$;

CREATE FUNCTION conv._ask_receipt_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ BEGIN
 IF NEW.request->>'action' IS NOT NULL AND NOT EXISTS(SELECT FROM conv.ask_action
 WHERE workspace_id=NEW.workspace_id AND conversation_id=NEW.conversation_id AND run_id=NEW.run_id AND request_hash=NEW.request_hash) THEN
 RAISE EXCEPTION 'action receipt required' USING ERRCODE='23514'; END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER ask_receipt_commit AFTER INSERT ON conv.run_control DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION conv._ask_receipt_guard();
CREATE FUNCTION conv._ask_publish_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r conv.run_control;
BEGIN
 SELECT * INTO r FROM conv.run_control WHERE workspace_id=NEW.workspace_id AND conversation_id=NEW.conversation_id AND run_id=NEW.origin_run_id FOR UPDATE;
 IF NOT FOUND OR NOT r.active OR r.deadline_at<=clock_timestamp() OR r.heartbeat_at<clock_timestamp()-interval '15 seconds' THEN
 RAISE EXCEPTION 'producer ended' USING ERRCODE='RA005'; END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER ask_publish_commit AFTER INSERT ON conv.ask_version DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION conv._ask_publish_guard();

-- Preserve historical text message ids; chip display text comes only from the
-- server's persisted user message, never a client label or a reinterpreted label.
CREATE OR REPLACE FUNCTION conv.stream_snapshot(c jsonb,rid uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cv conv.conversation; parts jsonb; cursors jsonb; users jsonb; active_ids jsonb;
BEGIN
 SELECT * INTO cv FROM conv.conversation WHERE report_id=rid;
 PERFORM conv._stream_scope(c,cv.id);
 SELECT coalesce(jsonb_agg(jsonb_build_object('run_id',e.run_id,'seq',e.seq,'event',e.event,'display',e.display) ORDER BY a.started_at,e.seq),'[]') INTO parts
 FROM conv.stream_event e JOIN conv.agent_run a ON a.id=e.run_id WHERE a.conversation_id=cv.id;
 SELECT coalesce(jsonb_object_agg(run_id,seq),'{}') INTO cursors FROM (SELECT e.run_id,max(e.seq) seq FROM conv.stream_event e
 JOIN conv.agent_run a ON a.id=e.run_id WHERE a.conversation_id=cv.id GROUP BY e.run_id) s;
 SELECT coalesce(jsonb_agg((CASE WHEN rc.request->>'action' IS NOT NULL THEN jsonb_build_object('id',m.id,'text',m.parts->0->'text')
 ELSE rc.request->'message' END)||jsonb_build_object('run_id',rc.run_id,'action',rc.request->'action',
 'answer_to',rc.request->'answer_to') ORDER BY a.started_at),'[]') INTO users
 FROM conv.run_control rc JOIN conv.agent_run a ON a.id=rc.run_id JOIN conv.message m ON m.workspace_id=a.workspace_id AND m.id=a.trigger_message_id
 WHERE rc.conversation_id=cv.id;
 SELECT coalesce(jsonb_agg(run_id),'[]') INTO active_ids FROM conv.run_control WHERE conversation_id=cv.id AND active;
 RETURN jsonb_build_object('title',cv.title,'conversation_id',cv.id,'user_messages',users,'parts',parts,'cursors',cursors,'active_run_ids',active_ids,'layout','[]'::jsonb);
END $$;
REVOKE ALL ON conv.ask_head,conv.ask_version,conv.ask_patch,conv.ask_action FROM PUBLIC,app_rw,rail_agent_writer;
REVOKE ALL ON FUNCTION conv._ask_scope(jsonb,uuid),conv._ask_merge(jsonb,jsonb),conv._ask_receipt_guard(),conv._ask_publish_guard(),
 conv.ask_get(jsonb,uuid,jsonb),conv.ask_put(jsonb,jsonb),conv.stream_admit_ask(jsonb,jsonb,timestamptz),conv.ask_action_put(jsonb,jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION conv.ask_get(jsonb,uuid,jsonb) TO app_rw,rail_agent_writer;
GRANT EXECUTE ON FUNCTION conv.ask_put(jsonb,jsonb),conv.stream_admit_ask(jsonb,jsonb,timestamptz),conv.ask_action_put(jsonb,jsonb,jsonb) TO rail_agent_writer;
RESET ROLE;
