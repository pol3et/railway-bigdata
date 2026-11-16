-- Direct widget actions: receipt and version publish in the same transaction.
SET ROLE data_owner;
CREATE TABLE serve.widget_action (
 workspace_id uuid NOT NULL, conversation_id uuid NOT NULL, client_request_id text NOT NULL,
 actor_id uuid NOT NULL, report_id uuid NOT NULL, widget_id uuid NOT NULL,
 request jsonb NOT NULL, context jsonb NOT NULL, reply jsonb,
 PRIMARY KEY(workspace_id,conversation_id,client_request_id),
 FOREIGN KEY(workspace_id,conversation_id) REFERENCES conv.conversation(workspace_id,id),
 FOREIGN KEY(workspace_id,report_id) REFERENCES serve.report(workspace_id,id),
 FOREIGN KEY(workspace_id,widget_id) REFERENCES serve.widget(workspace_id,id),
 CHECK(length(client_request_id) BETWEEN 1 AND 120)
);
CREATE FUNCTION serve._widget_action_scope(c jsonb,rid uuid,wid uuid DEFAULT NULL) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$ BEGIN
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 IF NOT EXISTS(SELECT FROM conv.conversation cv JOIN serve.report r ON r.id=cv.report_id AND r.workspace_id=cv.workspace_id
 WHERE cv.id=(c->>'conversation_id')::uuid AND cv.report_id=rid AND r.created_by=(c->>'user_id')::uuid)
 OR (wid IS NOT NULL AND NOT EXISTS(SELECT FROM serve.widget w WHERE w.id=wid
 AND w.workspace_id=(c->>'workspace_id')::uuid AND w.origin_conversation_id=(c->>'conversation_id')::uuid)) THEN
 RAISE EXCEPTION 'widget report scope refused' USING ERRCODE='42501'; END IF;
END $$;
CREATE FUNCTION serve.widget_action_begin(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old serve.widget_action;
BEGIN
 PERFORM serve._widget_action_scope(c,(p->>'report_id')::uuid,(p->>'widget_id')::uuid);
 IF p->>'conversation_id' IS DISTINCT FROM c->>'conversation_id' OR length(p->>'client_request_id') NOT BETWEEN 1 AND 120 THEN
 RAISE EXCEPTION 'invalid action identity' USING ERRCODE='22023'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(jsonb_build_array(c->'workspace_id',c->'conversation_id',p->'client_request_id')::text,27));
 SELECT * INTO old FROM serve.widget_action WHERE workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid AND client_request_id=p->>'client_request_id' FOR UPDATE;
 IF FOUND THEN
  IF old.actor_id<>(c->>'user_id')::uuid OR old.request<>p THEN
   RAISE EXCEPTION 'action identity differs' USING ERRCODE='40001'; END IF;
 ELSE
  INSERT INTO serve.widget_action VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,p->>'client_request_id',
   (c->>'user_id')::uuid,(p->>'report_id')::uuid,(p->>'widget_id')::uuid,p,c,null) RETURNING * INTO old;
 END IF;
 RETURN jsonb_build_object('context',old.context,'reply',old.reply);
END $$;
CREATE FUNCTION serve.widget_action_finish(c jsonb,request_id text,reply jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old serve.widget_action;
BEGIN
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 SELECT * INTO old FROM serve.widget_action WHERE workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid AND client_request_id=request_id FOR UPDATE;
 IF NOT FOUND OR old.actor_id<>(c->>'user_id')::uuid OR old.context<>c THEN
 RAISE EXCEPTION 'action scope refused' USING ERRCODE='42501'; END IF;
 IF old.reply IS NOT NULL AND old.reply<>reply THEN RAISE EXCEPTION 'receipt differs' USING ERRCODE='40001'; END IF;
 UPDATE serve.widget_action a SET reply=widget_action_finish.reply WHERE a.workspace_id=old.workspace_id
 AND a.conversation_id=old.conversation_id AND a.client_request_id=old.client_request_id;
 RETURN reply;
END $$;
CREATE FUNCTION serve.widget_actions(c jsonb,report_id uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE replies jsonb;
BEGIN
 PERFORM serve._widget_action_scope(c,report_id);
 SELECT coalesce(jsonb_agg(a.reply ORDER BY (a.reply->'widget'->>'version')::integer),'[]') INTO replies
 FROM serve.widget_action a WHERE a.workspace_id=(c->>'workspace_id')::uuid AND a.conversation_id=(c->>'conversation_id')::uuid
 AND a.report_id=widget_actions.report_id AND a.actor_id=(c->>'user_id')::uuid AND a.reply->>'ok'='true';
 RETURN replies;
END $$;
REVOKE ALL ON serve.widget_action FROM PUBLIC;
REVOKE ALL ON FUNCTION serve._widget_action_scope(jsonb,uuid,uuid),serve.widget_action_begin(jsonb,jsonb),
 serve.widget_action_finish(jsonb,text,jsonb),serve.widget_actions(jsonb,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION serve.widget_action_begin(jsonb,jsonb),serve.widget_action_finish(jsonb,text,jsonb) TO rail_widget_writer;
GRANT EXECUTE ON FUNCTION serve.widget_actions(jsonb,uuid) TO rail_widget_writer,app_rw;
RESET ROLE;
