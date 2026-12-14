-- Admit typed chart proposals through the existing human decision boundary.
SET ROLE data_owner;
CREATE OR REPLACE FUNCTION serve.approval_propose(c jsonb, request jsonb, preview jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE p serve.approval; rid uuid;
BEGIN
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 IF c->>'origin' IS DISTINCT FROM 'chat' OR c->>'tool_call_id' IS NULL
 OR request->'context' IS DISTINCT FROM c OR coalesce(request->>'tool','') NOT IN ('step_rescale','step_append','widget_annotate','widget_undo','report_add_widget','widget_reconfigure')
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
RESET ROLE;
