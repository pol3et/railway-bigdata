-- Task continuity is scoped to a conversation and the same admitted task.
SET ROLE data_owner;
CREATE TABLE conv.widget_edit_task (
 workspace_id uuid NOT NULL,conversation_id uuid NOT NULL,task_id uuid NOT NULL,
 question_id uuid NOT NULL,origin_run_id uuid NOT NULL,payload jsonb NOT NULL,
 claimed_run_id uuid,chosen_option text,created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(workspace_id,conversation_id,question_id),
 FOREIGN KEY(workspace_id,conversation_id,origin_run_id) REFERENCES conv.agent_run(workspace_id,conversation_id,id),
 FOREIGN KEY(workspace_id,conversation_id,claimed_run_id) REFERENCES conv.agent_run(workspace_id,conversation_id,id)
);
CREATE FUNCTION conv.edit_task_put(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t conv.widget_edit_task;
BEGIN
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 IF NOT EXISTS(SELECT FROM conv.agent_run WHERE workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid AND id=(c->>'agent_run_id')::uuid AND task_id=(c->>'task_id')::uuid)
 OR c->>'task_id' IS DISTINCT FROM c->>'turn_id' THEN RAISE EXCEPTION 'task scope refused' USING ERRCODE='42501'; END IF;
 IF jsonb_typeof(p->'options') IS DISTINCT FROM 'array' OR jsonb_array_length(p->'options') NOT BETWEEN 2 AND 4
 OR (p->>'active_ms')::integer NOT BETWEEN 0 AND 15000 OR (p->>'tool_count')::integer NOT BETWEEN 0 AND 16
 OR (p->>'model_count')::integer NOT BETWEEN 0 AND 20 THEN RAISE EXCEPTION 'invalid task' USING ERRCODE='22023'; END IF;
 INSERT INTO conv.widget_edit_task(workspace_id,conversation_id,task_id,question_id,origin_run_id,payload)
 VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,(c->>'task_id')::uuid,(p->>'question_id')::uuid,(c->>'agent_run_id')::uuid,p)
 ON CONFLICT DO NOTHING;
 SELECT * INTO t FROM conv.widget_edit_task WHERE workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid AND question_id=(p->>'question_id')::uuid;
 IF t.task_id<>(c->>'task_id')::uuid OR t.origin_run_id<>(c->>'agent_run_id')::uuid OR t.payload<>p THEN
 RAISE EXCEPTION 'task identity differs' USING ERRCODE='40001'; END IF;
 RETURN to_jsonb(t);
END $$;
CREATE FUNCTION conv.edit_task_get(c jsonb,qid uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t conv.widget_edit_task;
BEGIN
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 SELECT * INTO t FROM conv.widget_edit_task WHERE workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid AND question_id=qid;
 IF NOT FOUND THEN RAISE EXCEPTION 'task scope refused' USING ERRCODE='42501'; END IF;
 RETURN to_jsonb(t);
END $$;
CREATE FUNCTION conv.edit_task_claim(c jsonb,qid uuid,option_id text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE t conv.widget_edit_task;
BEGIN
 PERFORM conv.edit_task_get(c,qid);
 SELECT * INTO t FROM conv.widget_edit_task WHERE workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid AND question_id=qid FOR UPDATE;
 IF NOT (t.payload->'options' ? option_id) THEN RAISE EXCEPTION 'unknown choice' USING ERRCODE='22023'; END IF;
 IF NOT EXISTS(SELECT FROM conv.agent_run WHERE id=(c->>'agent_run_id')::uuid AND workspace_id=t.workspace_id
 AND conversation_id=t.conversation_id AND task_id=t.task_id) THEN RAISE EXCEPTION 'task scope refused' USING ERRCODE='42501'; END IF;
 IF t.claimed_run_id IS NOT NULL THEN
  IF t.claimed_run_id<>(c->>'agent_run_id')::uuid OR t.chosen_option<>option_id THEN RAISE EXCEPTION 'choice consumed' USING ERRCODE='40001'; END IF;
 ELSE
  IF (t.payload->>'active_ms')::integer>=15000 THEN RAISE EXCEPTION 'task budget expired' USING ERRCODE='55000'; END IF;
  UPDATE conv.widget_edit_task SET claimed_run_id=(c->>'agent_run_id')::uuid,chosen_option=option_id
  WHERE workspace_id=t.workspace_id AND conversation_id=t.conversation_id AND question_id=t.question_id RETURNING * INTO t;
 END IF;
 RETURN to_jsonb(t);
END $$;
CREATE FUNCTION conv.edit_manifest_allowed(c jsonb,handle text) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ BEGIN
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 RETURN EXISTS(SELECT FROM conv.widget_edit_task t
 JOIN conv.agent_run current_run ON current_run.id=(c->>'agent_run_id')::uuid AND current_run.workspace_id=t.workspace_id
 AND current_run.conversation_id=t.conversation_id AND current_run.task_id=t.task_id
 JOIN conv.agent_run original_run ON original_run.id=t.origin_run_id AND original_run.task_id=t.task_id
 JOIN serve.derived_result r ON r.handle=edit_manifest_allowed.handle AND r.agent_run_id=t.origin_run_id
 AND r.workspace_id=t.workspace_id AND r.conversation_id=t.conversation_id
 WHERE t.workspace_id=(c->>'workspace_id')::uuid AND t.conversation_id=(c->>'conversation_id')::uuid
 AND t.task_id=(c->>'task_id')::uuid AND t.payload->>'manifest_handle'=edit_manifest_allowed.handle
 AND (t.origin_run_id=current_run.id OR t.claimed_run_id=current_run.id));
END $$;
REVOKE ALL ON conv.widget_edit_task FROM PUBLIC;
REVOKE ALL ON FUNCTION conv.edit_task_put(jsonb,jsonb),conv.edit_task_get(jsonb,uuid),conv.edit_task_claim(jsonb,uuid,text),conv.edit_manifest_allowed(jsonb,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION conv.edit_task_put(jsonb,jsonb),conv.edit_task_claim(jsonb,uuid,text) TO rail_agent_writer;
GRANT EXECUTE ON FUNCTION conv.edit_task_get(jsonb,uuid) TO app_rw,rail_agent_writer;
GRANT EXECUTE ON FUNCTION conv.edit_manifest_allowed(jsonb,text) TO rail_result_reader,rail_step_runner,rail_widget_writer;
RESET ROLE;

SET ROLE data_owner;
CREATE OR REPLACE FUNCTION conv.stream_admit(c jsonb,req jsonb,deadline timestamptz) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old conv.run_control; admitted jsonb; ctx jsonb; task uuid; nowtext text; edit_task jsonb;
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
 edit_task:=CASE WHEN req->>'answer_to' IS NOT NULL THEN conv.edit_task_get(c||jsonb_build_object('conversation_id',req->'conversation_id'),(req->>'answer_to')::uuid) ELSE NULL END;
 task:=CASE WHEN edit_task IS NOT NULL THEN (edit_task->>'task_id')::uuid ELSE gen_random_uuid() END; nowtext:=to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"');
 ctx:=c||jsonb_build_object('conversation_id',req->'conversation_id','agent_run_id',null,'tool_call_id',null,
 'task_id',task,'turn_id',task,'origin','chat','base_version',null,'task',null,'idempotency_key',req->'client_request_id',
 'source_asof',nowtext,'system_asof',nowtext);
 IF edit_task IS NOT NULL THEN ctx:=ctx||jsonb_build_object('source_asof',edit_task->'payload'->'source_asof','system_asof',edit_task->'payload'->'system_asof'); END IF;
 admitted:=conv.cli_admit(ctx,jsonb_build_object('role','user','parts',jsonb_build_array(jsonb_build_object('type','text','text',req->'message'->'text')),
 'selection',jsonb_build_object('items',req->'selection'),'client_request_id',req->'client_request_id'),req->>'client_request_id');
 ctx:=ctx||jsonb_build_object('agent_run_id',admitted->'run'->'id');
 IF edit_task IS NOT NULL THEN PERFORM conv.edit_task_claim(ctx,(req->>'answer_to')::uuid,req->'message'->>'text'); END IF;
 INSERT INTO conv.run_control(workspace_id,conversation_id,run_id,request,request_hash,context,deadline_at)
 VALUES((ctx->>'workspace_id')::uuid,(ctx->>'conversation_id')::uuid,(ctx->>'agent_run_id')::uuid,req,serve._digest(req),ctx,deadline) RETURNING * INTO old;
 RETURN to_jsonb(old)||jsonb_build_object('replayed',false);
END $$;
RESET ROLE;
