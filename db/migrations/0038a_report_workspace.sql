-- BR: immutable transport receipts and scoped workspace reads.
SET ROLE data_owner;
CREATE TABLE serve.report_action (
 workspace_id uuid NOT NULL, user_id uuid NOT NULL REFERENCES app.user_account(id),
 report_id uuid NOT NULL, client_request_id uuid NOT NULL,
 operation text NOT NULL CHECK(operation IN ('layout','feedback')),
 request_hash text NOT NULL CHECK(request_hash ~ '^[0-9a-f]{64}$'),
 reply jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(workspace_id,user_id,report_id,client_request_id),
 FOREIGN KEY(workspace_id,report_id) REFERENCES serve.report(workspace_id,id)
);
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON serve.report_action
 FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();

CREATE FUNCTION serve.report_workspace(c jsonb,rid uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cid uuid; head integer; items jsonb; feedback jsonb; messages jsonb; widgets jsonb;
BEGIN
 SELECT id INTO cid FROM conv.conversation WHERE report_id=rid AND workspace_id=(c->>'workspace_id')::uuid;
 PERFORM conv._stream_scope(c,cid);
 SELECT coalesce(max(version),0) INTO head FROM serve.report_version WHERE report_id=rid AND workspace_id=(c->>'workspace_id')::uuid;
 SELECT coalesce(jsonb_agg(to_jsonb(i) ORDER BY item_key),'[]') INTO items FROM serve.report_item i WHERE report_id=rid AND version=head;
 SELECT coalesce(jsonb_agg(to_jsonb(f) ORDER BY f.created_at,f.id),'[]') INTO feedback FROM (
  SELECT DISTINCT ON (user_id,message_id,target_kind,target_id) * FROM conv.feedback
  WHERE workspace_id=(c->>'workspace_id')::uuid AND conversation_id=cid AND user_id=(c->>'user_id')::uuid
  ORDER BY user_id,message_id,target_kind,target_id,created_at DESC,id DESC) f;
 SELECT coalesce(jsonb_agg(jsonb_build_object('run_id',r.id,'message_id',m.id)),'[]') INTO messages
 FROM conv.agent_run r LEFT JOIN conv.message m ON m.agent_run_id=r.id AND m.role='assistant'
 WHERE r.workspace_id=(c->>'workspace_id')::uuid AND r.conversation_id=cid;
 SELECT coalesce(jsonb_agg(w.id),'[]') INTO widgets FROM serve.widget w
 WHERE w.workspace_id=(c->>'workspace_id')::uuid AND w.origin_conversation_id=cid;
 RETURN jsonb_build_object('conversation_id',cid,'report_version',head,'items',items,'feedback',feedback,'messages',messages,'widget_ids',widgets);
END $$;

CREATE FUNCTION serve.report_action_begin(c jsonb,rid uuid,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cid uuid; old serve.report_action;
BEGIN
 SELECT id INTO cid FROM conv.conversation WHERE report_id=rid AND workspace_id=(c->>'workspace_id')::uuid;
 PERFORM conv._stream_scope(c,cid);
 IF p->>'operation' NOT IN ('layout','feedback') OR p->>'operation' IS NULL THEN
  RAISE EXCEPTION 'invalid operation' USING ERRCODE='22023'; END IF;
 PERFORM 1 FROM serve.report WHERE id=rid AND workspace_id=(c->>'workspace_id')::uuid FOR UPDATE;
 SELECT * INTO old FROM serve.report_action WHERE workspace_id=(c->>'workspace_id')::uuid
 AND user_id=(c->>'user_id')::uuid AND report_id=rid AND client_request_id=(p->>'client_request_id')::uuid;
 IF old.client_request_id IS NOT NULL AND (old.request_hash<>serve._digest(p) OR old.operation<>p->>'operation') THEN
  RAISE EXCEPTION 'request identity reused' USING ERRCODE='40001'; END IF;
 RETURN jsonb_build_object('replayed',old.client_request_id IS NOT NULL,'reply',old.reply,'conversation_id',cid);
END $$;
CREATE FUNCTION serve.report_action_finish(c jsonb,rid uuid,p jsonb,reply jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE begun jsonb;
BEGIN
 begun:=serve.report_action_begin(c,rid,p);
 IF (begun->>'replayed')::boolean THEN
  IF begun->'reply'<>reply THEN RAISE EXCEPTION 'reply differs' USING ERRCODE='40001'; END IF;
  RETURN begun->'reply';
 END IF;
 INSERT INTO serve.report_action(workspace_id,user_id,report_id,client_request_id,operation,request_hash,reply)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,rid,(p->>'client_request_id')::uuid,p->>'operation',serve._digest(p),reply);
 RETURN reply;
END $$;
REVOKE ALL ON FUNCTION serve.report_workspace(jsonb,uuid),serve.report_action_begin(jsonb,uuid,jsonb),serve.report_action_finish(jsonb,uuid,jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION serve.report_workspace(jsonb,uuid),serve.report_action_begin(jsonb,uuid,jsonb),serve.report_action_finish(jsonb,uuid,jsonb,jsonb) TO app_rw;
GRANT SELECT ON serve.report_action TO admin_ro;
RESET ROLE;
