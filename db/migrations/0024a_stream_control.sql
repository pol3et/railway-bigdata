-- ST: durable journal and producer leases. No base-table grants to runtime roles.
SET ROLE data_owner;
CREATE TABLE conv.run_control (
 workspace_id uuid NOT NULL, conversation_id uuid NOT NULL, run_id uuid PRIMARY KEY,
 request jsonb NOT NULL, request_hash text NOT NULL, context jsonb NOT NULL,
 lease_token uuid NOT NULL DEFAULT gen_random_uuid(), heartbeat_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 deadline_at timestamptz NOT NULL, active boolean NOT NULL DEFAULT true,
 UNIQUE(workspace_id,run_id),
 FOREIGN KEY(workspace_id,conversation_id,run_id) REFERENCES conv.agent_run(workspace_id,conversation_id,id)
);
CREATE UNIQUE INDEX stream_one_active ON conv.run_control(workspace_id,conversation_id) WHERE active;
CREATE TABLE conv.stream_event (
 workspace_id uuid NOT NULL, run_id uuid NOT NULL, seq bigint NOT NULL CHECK(seq>0), event jsonb NOT NULL,
 display jsonb, PRIMARY KEY(workspace_id,run_id,seq),
 FOREIGN KEY(workspace_id,run_id) REFERENCES conv.agent_run(workspace_id,id)
);
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON conv.stream_event
 FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();

CREATE FUNCTION conv._stream_scope(c jsonb,cid uuid) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$ BEGIN
 PERFORM serve._context(c-'agent_run_id'-'tool_call_id'-'task_id'-'turn_id',false);
 IF NOT EXISTS(SELECT FROM conv.conversation WHERE id=cid AND workspace_id=(c->>'workspace_id')::uuid
 AND created_by=(c->>'user_id')::uuid AND status<>'trashed') THEN
 RAISE EXCEPTION 'scope refused' USING ERRCODE='42501'; END IF;
END $$;
CREATE FUNCTION conv.stream_bootstrap(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cid uuid; rid uuid; old conv.conversation;
BEGIN
 PERFORM serve._context(c-'conversation_id',false);
 PERFORM serve._keys(p,ARRAY['client_request_id','title'],ARRAY['client_request_id','title']);
 IF length(p->>'title') NOT BETWEEN 1 AND 200 OR length(p->>'client_request_id') NOT BETWEEN 1 AND 200 THEN
 RAISE EXCEPTION 'invalid bootstrap' USING ERRCODE='22023'; END IF;
 cid:=md5(jsonb_build_array(c->'workspace_id',c->'user_id',p->'client_request_id')::text)::uuid;
 rid:=md5('report:'||cid::text)::uuid;
 PERFORM pg_advisory_xact_lock(hashtextextended(cid::text,0));
 SELECT * INTO old FROM conv.conversation WHERE id=cid;
 IF FOUND THEN
  IF old.title<>p->>'title' THEN RAISE EXCEPTION 'request differs' USING ERRCODE='40001'; END IF;
 ELSE
  INSERT INTO serve.report(id,workspace_id,created_by,title) VALUES(rid,(c->>'workspace_id')::uuid,(c->>'user_id')::uuid,p->>'title');
  INSERT INTO conv.conversation(id,workspace_id,created_by,title,report_id)
   VALUES(cid,(c->>'workspace_id')::uuid,(c->>'user_id')::uuid,p->>'title',rid);
 END IF;
 RETURN jsonb_build_object('conversation_id',cid,'report_id',rid);
END $$;
CREATE FUNCTION conv.stream_admit(c jsonb,req jsonb,deadline timestamptz) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old conv.run_control; admitted jsonb; ctx jsonb; task uuid; nowtext text;
BEGIN
 PERFORM conv._stream_scope(c,(req->>'conversation_id')::uuid);
 PERFORM 1 FROM conv.conversation WHERE id=(req->>'conversation_id')::uuid FOR UPDATE;
 SELECT rc.* INTO old FROM conv.run_control rc JOIN conv.agent_run ar ON ar.id=rc.run_id
 WHERE rc.conversation_id=(req->>'conversation_id')::uuid AND ar.client_request_id=req->>'client_request_id';
 IF FOUND THEN
  IF old.request_hash<>serve._digest(req) THEN RAISE EXCEPTION 'request differs' USING ERRCODE='40001'; END IF;
  RETURN to_jsonb(old)||jsonb_build_object('replayed',true);
 END IF;
 IF EXISTS(SELECT FROM conv.agent_run WHERE conversation_id=(req->>'conversation_id')::uuid AND status='running') THEN
 RAISE EXCEPTION 'active turn' USING ERRCODE='40001'; END IF;
 IF deadline<=clock_timestamp() OR deadline>clock_timestamp()+interval '46 seconds' THEN
 RAISE EXCEPTION 'invalid deadline' USING ERRCODE='22023'; END IF;
 task:=gen_random_uuid(); nowtext:=to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"');
 ctx:=c||jsonb_build_object('conversation_id',req->'conversation_id','agent_run_id',null,'tool_call_id',null,
 'task_id',task,'turn_id',task,'origin','chat','base_version',null,'task',null,'idempotency_key',req->'client_request_id',
 'source_asof',nowtext,'system_asof',nowtext);
 admitted:=conv.cli_admit(ctx,jsonb_build_object('role','user','parts',jsonb_build_array(jsonb_build_object('type','text','text',req->'message'->'text')),
 'selection',jsonb_build_object('items',req->'selection'),'client_request_id',req->'client_request_id'),req->>'client_request_id');
 ctx:=ctx||jsonb_build_object('agent_run_id',admitted->'run'->'id');
 INSERT INTO conv.run_control(workspace_id,conversation_id,run_id,request,request_hash,context,deadline_at)
 VALUES((ctx->>'workspace_id')::uuid,(ctx->>'conversation_id')::uuid,(ctx->>'agent_run_id')::uuid,req,serve._digest(req),ctx,deadline) RETURNING * INTO old;
 RETURN to_jsonb(old)||jsonb_build_object('replayed',false);
END $$;
CREATE FUNCTION conv._stream_lock(c jsonb) RETURNS conv.run_control
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$ DECLARE r conv.run_control; BEGIN
 SELECT * INTO r FROM conv.run_control WHERE run_id=(c->>'agent_run_id')::uuid;
 PERFORM conv._stream_scope(c,r.conversation_id);
 PERFORM 1 FROM conv.agent_run WHERE id=r.run_id FOR UPDATE;
 SELECT * INTO r FROM conv.run_control WHERE run_id=r.run_id FOR UPDATE;
 RETURN r;
END $$;
CREATE FUNCTION conv.stream_append(c jsonb,e jsonb,d jsonb) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r conv.run_control; last conv.stream_event; n bigint;
BEGIN
 r:=conv._stream_lock(c);
 IF NOT r.active OR r.deadline_at<=clock_timestamp() OR r.heartbeat_at<clock_timestamp()-interval '15 seconds' THEN
 RAISE EXCEPTION 'producer ended' USING ERRCODE='55000'; END IF;
 IF e->>'type'='data-run' THEN RAISE EXCEPTION 'use stream_finish' USING ERRCODE='22023'; END IF;
 SELECT * INTO last FROM conv.stream_event WHERE run_id=r.run_id AND event->>'part_id'=e->>'part_id' ORDER BY seq DESC LIMIT 1;
 IF FOUND AND last.event-'seq'=e-'seq' AND last.display IS NOT DISTINCT FROM d THEN RETURN last.seq; END IF;
 SELECT coalesce(max(seq),0)+1 INTO n FROM conv.stream_event WHERE run_id=r.run_id;
 INSERT INTO conv.stream_event VALUES(r.workspace_id,r.run_id,n,e||jsonb_build_object('seq',n),d);
 RETURN n;
END $$;
CREATE FUNCTION conv.stream_read(c jsonb,rid uuid,after_seq bigint) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r conv.run_control; events jsonb; high bigint;
BEGIN
 SELECT * INTO r FROM conv.run_control WHERE run_id=rid;
 PERFORM conv._stream_scope(c,r.conversation_id);
 SELECT coalesce(max(seq),0) INTO high FROM conv.stream_event WHERE run_id=rid;
 IF after_seq<0 OR after_seq>high THEN RAISE EXCEPTION 'invalid cursor' USING ERRCODE='22023'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('seq',seq,'event',event,'display',display) ORDER BY seq),'[]') INTO events
 FROM conv.stream_event WHERE run_id=rid AND seq>after_seq;
 RETURN jsonb_build_object('events',events,'cursor',high,'active',r.active,'context',r.context,'request',r.request);
END $$;
CREATE FUNCTION conv.stream_heartbeat(c jsonb,token uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ DECLARE r conv.run_control; BEGIN
 r:=conv._stream_lock(c);
 IF NOT r.active OR r.lease_token<>token OR r.deadline_at<=clock_timestamp() OR r.heartbeat_at<clock_timestamp()-interval '15 seconds' THEN RETURN false; END IF;
 UPDATE conv.run_control SET heartbeat_at=clock_timestamp() WHERE run_id=r.run_id;
 RETURN true;
END $$;
CREATE FUNCTION conv.stream_finish(c jsonb,terminal jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r conv.run_control; n bigint; e jsonb; parts jsonb; m jsonb; status text;
BEGIN
 r:=conv._stream_lock(c);
 IF NOT r.active THEN SELECT event INTO e FROM conv.stream_event WHERE run_id=r.run_id AND event->>'type'='data-run'; RETURN e; END IF;
 status:=terminal->'data'->>'status';
 IF status NOT IN ('completed','partial','needs_input','awaiting_approval','refused','failed','cancelled') THEN
 RAISE EXCEPTION 'invalid terminal' USING ERRCODE='22023'; END IF;
 SELECT coalesce(max(seq),0)+1 INTO n FROM conv.stream_event WHERE run_id=r.run_id;
 e:=terminal||jsonb_build_object('seq',n,'part_id','r:'||r.run_id,'type','data-run');
 INSERT INTO conv.stream_event VALUES(r.workspace_id,r.run_id,n,e,null);
 SELECT jsonb_agg(event ORDER BY seq) INTO parts FROM conv.stream_event WHERE run_id=r.run_id;
 m:=conv.append_message(r.context,jsonb_build_object('role','assistant','parts',parts,'client_request_id',r.request->>'client_request_id'||':answer'));
 PERFORM conv.finish_run(r.context,r.run_id,jsonb_build_object('status',status,'terminal_reason',e->'data'->'finish_reason',
 'totals',e->'data','final_message_id',m->'id'));
 UPDATE conv.run_control SET active=false WHERE run_id=r.run_id;
 RETURN e;
END $$;
CREATE FUNCTION conv.stream_cancel(c jsonb,rid uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ DECLARE r conv.run_control; e jsonb; BEGIN
 r:=conv._stream_lock(c||jsonb_build_object('agent_run_id',rid));
 e:=conv.stream_finish(r.context,jsonb_build_object('data',jsonb_build_object('status','cancelled','finish_reason','CANCELLED','widget_ids','[]'::jsonb,
 'latency_ms',0,'first_widget_ms',null,'spend_micros',null,'budget','reserved')));
 RETURN jsonb_build_object('run_id',rid,'status',e->'data'->'status');
END $$;
CREATE FUNCTION conv.stream_reconcile(c jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ DECLARE r conv.run_control; done jsonb:='[]'; e jsonb; widgets jsonb; BEGIN
 FOR r IN SELECT rc.* FROM conv.run_control rc JOIN conv.conversation cv ON cv.id=rc.conversation_id
 WHERE rc.workspace_id=(c->>'workspace_id')::uuid AND cv.created_by=(c->>'user_id')::uuid AND rc.active
 AND (rc.heartbeat_at<clock_timestamp()-interval '15 seconds' OR rc.deadline_at<=clock_timestamp()) LOOP
  r:=conv._stream_lock(r.context);
  IF NOT r.active OR (r.heartbeat_at>=clock_timestamp()-interval '15 seconds' AND r.deadline_at>clock_timestamp()) THEN CONTINUE; END IF;
  SELECT coalesce(jsonb_agg(widget_id),'[]') INTO widgets FROM serve.widget_version WHERE agent_run_id=r.run_id;
  e:=conv.stream_finish(r.context,jsonb_build_object('data',jsonb_build_object('status',CASE WHEN jsonb_array_length(widgets)>0 THEN 'partial' ELSE 'failed' END,
   'finish_reason','HOST_INTERRUPTED','widget_ids',widgets,'latency_ms',0,'first_widget_ms',null,'spend_micros',null,'budget','reserved')));
  done:=done||jsonb_build_array(r.run_id);
 END LOOP;
 RETURN done;
END $$;
CREATE FUNCTION conv.stream_snapshot(c jsonb,rid uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cv conv.conversation; parts jsonb; cursors jsonb; users jsonb; active_ids jsonb;
BEGIN
 SELECT * INTO cv FROM conv.conversation WHERE report_id=rid;
 PERFORM conv._stream_scope(c,cv.id);
 SELECT coalesce(jsonb_agg(jsonb_build_object('run_id',e.run_id,'seq',e.seq,'event',e.event,'display',e.display) ORDER BY a.started_at,e.seq),'[]') INTO parts
 FROM conv.stream_event e JOIN conv.agent_run a ON a.id=e.run_id WHERE a.conversation_id=cv.id;
 SELECT coalesce(jsonb_object_agg(run_id,seq),'{}') INTO cursors FROM (SELECT e.run_id,max(e.seq) seq FROM conv.stream_event e
 JOIN conv.agent_run a ON a.id=e.run_id WHERE a.conversation_id=cv.id GROUP BY e.run_id) s;
 SELECT coalesce(jsonb_agg(rc.request->'message'||jsonb_build_object('run_id',rc.run_id) ORDER BY a.started_at),'[]') INTO users
 FROM conv.run_control rc JOIN conv.agent_run a ON a.id=rc.run_id WHERE rc.conversation_id=cv.id;
 SELECT coalesce(jsonb_agg(run_id),'[]') INTO active_ids FROM conv.run_control WHERE conversation_id=cv.id AND active;
 RETURN jsonb_build_object('title',cv.title,'conversation_id',cv.id,'user_messages',users,'parts',parts,'cursors',cursors,'active_run_ids',active_ids,'layout','[]'::jsonb);
END $$;
CREATE FUNCTION conv.stream_inspect(c jsonb,rid uuid,eid uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ DECLARE rc conv.run_control; captures jsonb; BEGIN
 SELECT * INTO rc FROM conv.run_control WHERE run_id=rid;
 PERFORM conv._stream_scope(c,rc.conversation_id);
 -- Inspect only captures present in a result selected by this run (not its private full-corpus manifest).
 SELECT coalesce(jsonb_agg(DISTINCT cap),'[]') INTO captures FROM serve.derived_result dr,
 LATERAL jsonb_array_elements(coalesce(dr.render_tables->'captures','[]')) cap
 WHERE dr.agent_run_id=rid AND dr.workspace_id=rc.workspace_id AND cap->>'evidence_id'=eid::text;
 IF captures='[]'::jsonb THEN RAISE EXCEPTION 'evidence unavailable' USING ERRCODE='42501'; END IF;
 RETURN jsonb_build_object('evidence_id',eid,'captures',captures);
END $$;
CREATE FUNCTION conv._stream_write_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ DECLARE r conv.run_control; BEGIN
 IF NEW.agent_run_id IS NULL THEN RETURN NEW; END IF;
 PERFORM 1 FROM conv.agent_run WHERE id=NEW.agent_run_id FOR UPDATE;
 SELECT * INTO r FROM conv.run_control WHERE run_id=NEW.agent_run_id FOR UPDATE;
 IF FOUND AND (NOT r.active OR r.deadline_at<=clock_timestamp() OR r.heartbeat_at<clock_timestamp()-interval '15 seconds') THEN
 RAISE EXCEPTION 'stream producer ended' USING ERRCODE='55000'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER stream_result_write BEFORE INSERT ON serve.derived_result FOR EACH ROW EXECUTE FUNCTION conv._stream_write_guard();
CREATE TRIGGER stream_widget_write BEFORE INSERT ON serve.widget_version FOR EACH ROW EXECUTE FUNCTION conv._stream_write_guard();
CREATE CONSTRAINT TRIGGER stream_result_commit AFTER INSERT ON serve.derived_result DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION conv._stream_write_guard();
CREATE CONSTRAINT TRIGGER stream_widget_commit AFTER INSERT ON serve.widget_version DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION conv._stream_write_guard();
DO $$ DECLARE f record; BEGIN
 FOR f IN SELECT p.oid::regprocedure sig FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='conv' AND (p.proname LIKE 'stream_%' OR p.proname LIKE '_stream_%') LOOP
 EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC',f.sig); END LOOP;
END $$;
GRANT EXECUTE ON FUNCTION conv.stream_bootstrap(jsonb,jsonb),conv.stream_read(jsonb,uuid,bigint),conv.stream_snapshot(jsonb,uuid),conv.stream_inspect(jsonb,uuid,uuid),conv.stream_cancel(jsonb,uuid) TO app_rw,rail_agent_writer;
GRANT EXECUTE ON FUNCTION conv.stream_admit(jsonb,jsonb,timestamptz),conv.stream_append(jsonb,jsonb,jsonb),conv.stream_heartbeat(jsonb,uuid),conv.stream_finish(jsonb,jsonb),conv.stream_reconcile(jsonb) TO rail_agent_writer;
RESET ROLE;
SET ROLE data_owner;
CREATE FUNCTION conv.stream_candidates(c jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ DECLARE ids jsonb; BEGIN
 PERFORM serve._context(c,false);
 SELECT coalesce(jsonb_agg(rc.run_id),'[]') INTO ids FROM conv.run_control rc JOIN conv.conversation cv ON cv.id=rc.conversation_id
 WHERE rc.workspace_id=(c->>'workspace_id')::uuid AND cv.created_by=(c->>'user_id')::uuid AND rc.active
 AND (rc.deadline_at<=clock_timestamp() OR rc.heartbeat_at<clock_timestamp()-interval '15 seconds');
 RETURN ids;
END $$;
CREATE FUNCTION conv.stream_recovery(c jsonb,rid uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ DECLARE r conv.run_control; versions jsonb; BEGIN
 r:=conv._stream_lock(c||jsonb_build_object('agent_run_id',rid));
 SELECT coalesce(jsonb_agg(jsonb_build_object('widget_id',v.widget_id,'version',v.version)),'[]') INTO versions
 FROM serve.widget_version v WHERE v.agent_run_id=rid AND NOT EXISTS(SELECT FROM conv.stream_event e
 WHERE e.run_id=rid AND e.event->>'part_id'='w:'||v.widget_id||':'||v.version);
 RETURN jsonb_build_object('context',r.context,'active',r.active,'widgets',versions,
 'expired',r.deadline_at<=clock_timestamp() OR r.heartbeat_at<clock_timestamp()-interval '15 seconds');
END $$;
CREATE FUNCTION conv.stream_recover_append(c jsonb,e jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ DECLARE r conv.run_control; n bigint; BEGIN
 r:=conv._stream_lock(c);
 IF NOT r.active THEN RETURN; END IF;
 IF e->>'type'<>'data-widget' OR NOT EXISTS(SELECT FROM serve.widget_version WHERE agent_run_id=r.run_id
 AND widget_id=(e->'data'->>'widget_id')::uuid AND version=(e->'data'->>'version')::integer) THEN
 RAISE EXCEPTION 'recovery scope refused' USING ERRCODE='42501'; END IF;
 IF EXISTS(SELECT FROM conv.stream_event WHERE run_id=r.run_id AND event->>'part_id'=e->>'part_id') THEN RETURN; END IF;
 SELECT coalesce(max(seq),0)+1 INTO n FROM conv.stream_event WHERE run_id=r.run_id;
 INSERT INTO conv.stream_event VALUES(r.workspace_id,r.run_id,n,e||jsonb_build_object('seq',n),null);
END $$;
REVOKE ALL ON FUNCTION conv.stream_candidates(jsonb),conv.stream_recovery(jsonb,uuid),conv.stream_recover_append(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION conv.stream_candidates(jsonb),conv.stream_recovery(jsonb,uuid),conv.stream_recover_append(jsonb,jsonb) TO rail_agent_writer;
RESET ROLE;
