-- Additive saved-work proposals. Model/workspace roles cannot accept proposals.
SET ROLE data_owner;
CREATE TABLE serve.approval (
 workspace_id uuid NOT NULL, id uuid NOT NULL DEFAULT gen_random_uuid(),
 conversation_id uuid NOT NULL, user_id uuid NOT NULL, widget_id uuid NOT NULL,
 report_id uuid, request_key text NOT NULL, request jsonb NOT NULL, preview jsonb NOT NULL,
 status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','accepted','rejected','expired')),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '15 minutes',
 decided_at timestamptz, decided_by uuid, applied_at timestamptz, reply jsonb,
 PRIMARY KEY(workspace_id,id), UNIQUE(workspace_id,conversation_id,request_key),
 FOREIGN KEY(workspace_id,conversation_id) REFERENCES conv.conversation(workspace_id,id),
 FOREIGN KEY(workspace_id,widget_id) REFERENCES serve.widget(workspace_id,id),
 FOREIGN KEY(workspace_id,report_id) REFERENCES serve.report(workspace_id,id),
 FOREIGN KEY(user_id) REFERENCES app.user_account(id),
 FOREIGN KEY(decided_by) REFERENCES app.user_account(id),
 CHECK(length(request_key) BETWEEN 1 AND 120),
 CHECK((status IN ('accepted','rejected')) = (decided_by IS NOT NULL)),
 CHECK((status='pending') = (decided_at IS NULL)),
 CHECK((reply IS NULL) = (applied_at IS NULL))
);
CREATE FUNCTION serve.approval_propose(c jsonb, request jsonb, preview jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE p serve.approval; rid uuid;
BEGIN
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 IF c->>'origin' IS DISTINCT FROM 'chat' OR c->>'tool_call_id' IS NULL
 OR request->'context' IS DISTINCT FROM c OR coalesce(request->>'tool','') NOT IN ('step_rescale','step_append','widget_annotate','widget_undo','report_add_widget')
 OR NOT EXISTS(SELECT FROM serve.widget WHERE id=(request->'arguments'->>'widget_id')::uuid
   AND workspace_id=(c->>'workspace_id')::uuid AND origin_conversation_id=(c->>'conversation_id')::uuid)
 OR length(preview->>'sha256') IS DISTINCT FROM 64 THEN
  RAISE EXCEPTION 'proposal scope refused' USING ERRCODE='42501';
 END IF;
 SELECT report_id INTO rid FROM conv.conversation WHERE id=(c->>'conversation_id')::uuid;
 INSERT INTO serve.approval(workspace_id,conversation_id,user_id,widget_id,report_id,request_key,request,preview)
 VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,(c->>'user_id')::uuid,
 (request->'arguments'->>'widget_id')::uuid,rid,c->>'idempotency_key',request,preview)
 ON CONFLICT(workspace_id,conversation_id,request_key) DO NOTHING;
 SELECT * INTO p FROM serve.approval WHERE workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid AND request_key=c->>'idempotency_key' FOR UPDATE;
 IF p.request<>request OR p.preview<>preview THEN
  RAISE EXCEPTION 'proposal identity differs' USING ERRCODE='22023';
 END IF;
 IF p.status='pending' AND p.expires_at<=clock_timestamp() THEN
  UPDATE serve.approval SET status='expired',decided_at=expires_at WHERE workspace_id=p.workspace_id AND id=p.id RETURNING * INTO p;
 END IF;
 RETURN to_jsonb(p);
END $$;

CREATE FUNCTION serve.approval_saved_report(c jsonb) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rid uuid;
BEGIN
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 SELECT report_id INTO rid FROM conv.conversation WHERE id=(c->>'conversation_id')::uuid;
 -- The first answer may draft its board. Follow-up additions change saved work.
 RETURN EXISTS(SELECT FROM conv.stream_event e JOIN conv.agent_run r ON r.id=e.run_id
  WHERE r.conversation_id=(c->>'conversation_id')::uuid AND r.id IS DISTINCT FROM (c->>'agent_run_id')::uuid
  AND e.event->>'type'='data-widget') OR EXISTS(SELECT FROM serve.widget_action WHERE report_id=rid AND reply->>'ok'='true');
END $$;

CREATE FUNCTION serve.approval_unpublished(c jsonb,wid uuid) RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 RETURN EXISTS(SELECT FROM serve.approval WHERE workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid AND widget_id=wid AND request->>'tool'='report_add_widget');
END $$;

CREATE FUNCTION serve.approval_widget_tasks(c jsonb,wid uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE tasks jsonb;
BEGIN
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 -- The just-created version is visible in its application transaction before
 -- the rendered receipt is stored. Match its immutable request, never a guessed head.
 SELECT coalesce(jsonb_object_agg(v.version,a.request->'context'->'task_id'),'{}') INTO tasks
 FROM serve.approval a JOIN serve.widget_version v ON v.workspace_id=a.workspace_id AND v.widget_id=a.widget_id
 JOIN serve.derived_result r ON r.workspace_id=v.workspace_id AND r.handle=v.spec->'provenance'->>'lineage_root'
 WHERE a.workspace_id=(c->>'workspace_id')::uuid AND a.conversation_id=(c->>'conversation_id')::uuid
 AND a.widget_id=wid AND a.status='accepted' AND a.request->>'tool'<>'report_add_widget'
 AND r.normalised_args=a.request;
 RETURN tasks;
END $$;

CREATE FUNCTION serve.approval_read(c jsonb,pid uuid,locked boolean DEFAULT false) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE p serve.approval;
BEGIN
 SELECT * INTO p FROM serve.approval WHERE workspace_id=(c->>'workspace_id')::uuid AND id=pid;
 IF NOT FOUND OR p.user_id IS DISTINCT FROM (c->>'user_id')::uuid THEN
  RAISE EXCEPTION 'proposal unavailable' USING ERRCODE='42501';
 END IF;
 PERFORM conv._stream_scope(c,p.conversation_id);
 IF locked THEN SELECT * INTO p FROM serve.approval WHERE workspace_id=p.workspace_id AND id=pid FOR UPDATE; END IF;
 IF p.status='pending' AND p.expires_at<=clock_timestamp() THEN
  UPDATE serve.approval SET status='expired',decided_at=expires_at WHERE workspace_id=p.workspace_id AND id=p.id AND status='pending';
  SELECT * INTO p FROM serve.approval WHERE workspace_id=(c->>'workspace_id')::uuid AND id=pid;
 END IF;
 RETURN to_jsonb(p);
END $$;

CREATE FUNCTION serve.approval_list(c jsonb,rid uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 PERFORM serve._report_scope(c,rid,false);
 UPDATE serve.approval SET status='expired',decided_at=expires_at
 WHERE workspace_id=(c->>'workspace_id')::uuid AND report_id=rid AND user_id=(c->>'user_id')::uuid
 AND status='pending' AND expires_at<=clock_timestamp();
 SELECT coalesce(jsonb_agg(to_jsonb(p)-'request'-'reply' ORDER BY p.created_at DESC),'[]') INTO result
 FROM (SELECT * FROM serve.approval WHERE workspace_id=(c->>'workspace_id')::uuid AND report_id=rid
 AND user_id=(c->>'user_id')::uuid ORDER BY created_at DESC LIMIT 50) p;
 RETURN result;
END $$;

CREATE FUNCTION serve.approval_decide(c jsonb,pid uuid,decision text,preview_sha text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE p jsonb;
BEGIN
 p:=serve.approval_read(c,pid,true);
 IF coalesce(decision,'') NOT IN ('accepted','rejected') OR preview_sha IS DISTINCT FROM p->'preview'->>'sha256' THEN
  RAISE EXCEPTION 'invalid decision or changed preview' USING ERRCODE='22023';
 END IF;
 IF p->>'status'='pending' THEN
  UPDATE serve.approval SET status=decision,decided_by=(c->>'user_id')::uuid,decided_at=clock_timestamp()
  WHERE workspace_id=(c->>'workspace_id')::uuid AND id=pid RETURNING to_jsonb(approval.*) INTO p;
 ELSIF p->>'status'<>decision AND p->>'status'<>'expired' THEN
  RAISE EXCEPTION 'decision already recorded' USING ERRCODE='40001';
 END IF;
 RETURN p-'request'-'reply';
END $$;

CREATE FUNCTION serve.approval_finish(c jsonb,pid uuid,edit_context jsonb,result jsonb) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE p jsonb; rid uuid;
BEGIN
 p:=serve.approval_read(c,pid,true);
 IF p->>'status' IS DISTINCT FROM 'accepted' OR p->'reply' IS DISTINCT FROM 'null'::jsonb OR result->>'ok' IS DISTINCT FROM 'true'
 OR result->'widget'->>'widget_id' IS DISTINCT FROM p->>'widget_id'
 OR (result->'widget'->>'version')::integer IS DISTINCT FROM (p->'preview'->>'base_version')::integer+1 THEN
  RAISE EXCEPTION 'accepted proposal required' USING ERRCODE='42501';
 END IF;
 rid:=(p->>'report_id')::uuid;
 IF rid IS NOT NULL THEN
  PERFORM serve._widget_action_scope(edit_context,rid,(p->>'widget_id')::uuid);
  -- Reuse the existing receipt publication trigger so report history/reloads agree.
  INSERT INTO serve.widget_action(workspace_id,conversation_id,client_request_id,actor_id,report_id,widget_id,request,context)
  VALUES((p->>'workspace_id')::uuid,(p->>'conversation_id')::uuid,'approval:'||pid,
   (p->>'user_id')::uuid,rid,(p->>'widget_id')::uuid,p->'request',edit_context);
  UPDATE serve.widget_action SET reply=result WHERE workspace_id=(p->>'workspace_id')::uuid
   AND conversation_id=(p->>'conversation_id')::uuid AND client_request_id='approval:'||pid;
 END IF;
 UPDATE serve.approval SET reply=result,applied_at=clock_timestamp()
 WHERE workspace_id=(p->>'workspace_id')::uuid AND id=pid;
END $$;

REVOKE ALL ON serve.approval FROM PUBLIC;
REVOKE ALL ON FUNCTION serve.approval_propose(jsonb,jsonb,jsonb),serve.approval_read(jsonb,uuid,boolean),
 serve.approval_list(jsonb,uuid),serve.approval_decide(jsonb,uuid,text,text),serve.approval_finish(jsonb,uuid,jsonb,jsonb),
 serve.approval_saved_report(jsonb),serve.approval_unpublished(jsonb,uuid),serve.approval_widget_tasks(jsonb,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION serve.approval_saved_report(jsonb),serve.approval_unpublished(jsonb,uuid) TO rail_widget_writer;
-- Match read_widget's read roles: frozen selection also reads advisory history.
-- This exposes task identities only, never proposal decisions or execution.
GRANT EXECUTE ON FUNCTION serve.approval_widget_tasks(jsonb,uuid) TO rail_widget_writer,rail_result_reader,app_rw;
GRANT EXECUTE ON FUNCTION serve.approval_propose(jsonb,jsonb,jsonb),serve.approval_finish(jsonb,uuid,jsonb,jsonb) TO rail_widget_writer;
GRANT EXECUTE ON FUNCTION serve.approval_read(jsonb,uuid,boolean) TO rail_widget_writer,app_rw;
GRANT EXECUTE ON FUNCTION serve.approval_list(jsonb,uuid),serve.approval_decide(jsonb,uuid,text,text) TO app_rw;
RESET ROLE;
