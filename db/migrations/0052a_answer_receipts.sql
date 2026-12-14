-- Read-only answer metadata and named host guards; no approval policy changes.
SET ROLE data_owner;
CREATE FUNCTION conv.record_answer_guard(c jsonb,guard_name text,outcome text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM serve._context(c);
 PERFORM conv._stream_scope(c,(c->>'conversation_id')::uuid);
 IF c->>'agent_run_id' IS NULL OR guard_name IS NULL OR outcome IS NULL OR guard_name NOT IN ('isolation_prefix','document_finalizer','checked_answer')
 OR outcome NOT IN ('applied','blocked') THEN
  RAISE EXCEPTION 'invalid guard receipt' USING ERRCODE='22023';
 END IF;
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result,at)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,'answer_guard','agent_run',c->>'agent_run_id',
  md5('answer-guard:'||(c->>'agent_run_id')||':'||guard_name||':'||outcome)::uuid,
  jsonb_build_object('name',guard_name),jsonb_build_object('outcome',outcome),clock_timestamp())
 ON CONFLICT(workspace_id,request_id) DO NOTHING;
END $$;

CREATE FUNCTION conv.stream_details(c jsonb,rid uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE run conv.agent_run; calls jsonb; guards jsonb; approval jsonb;
BEGIN
 SELECT * INTO run FROM conv.agent_run WHERE id=rid AND workspace_id=(c->>'workspace_id')::uuid;
 IF NOT FOUND THEN RAISE EXCEPTION 'run unavailable' USING ERRCODE='42501'; END IF;
 PERFORM conv._stream_scope(c,run.conversation_id);
 SELECT coalesce(jsonb_agg(jsonb_build_object(
  'model_id',coalesce(m.model_id,a.params->>'model_id'),'profile',coalesce(m.model_profile,a.params->>'profile'),
  'settled_micro_usd',(SELECT sum(s.amount_micro_usd) FROM ops.spend_entry s
    WHERE s.workspace_id=a.workspace_id AND s.model_call_id=a.request_id AND s.kind IN ('settlement','adjustment')),
  'reserved_micro_usd',(SELECT coalesce(sum(s.amount_micro_usd),0) FROM ops.spend_entry s
    WHERE s.workspace_id=a.workspace_id AND (s.id=a.request_id OR s.reverses_entry_id=a.request_id AND s.kind='release'))
 ) ORDER BY a.at,a.id),'[]') INTO calls
 FROM ops.admin_action a LEFT JOIN ops.model_call m ON m.id=a.request_id AND m.workspace_id=a.workspace_id
 WHERE a.workspace_id=run.workspace_id AND a.action='model_attempt_started' AND a.params->>'admitted'='true'
 AND a.params#>>'{run_ref,agent_run_id}'=rid::text;
 SELECT coalesce(jsonb_agg(jsonb_build_object('name',a.params->>'name','outcome',a.result->>'outcome') ORDER BY a.at,a.id),'[]') INTO guards
 FROM ops.admin_action a WHERE a.workspace_id=run.workspace_id AND a.action='answer_guard' AND a.target_id=rid::text;
 IF EXISTS(SELECT FROM ops.model_call WHERE workspace_id=run.workspace_id AND agent_run_id=rid AND status='rejected') THEN
  guards:=guards||jsonb_build_array(jsonb_build_object('name','model_output_contract','outcome','blocked'));
 END IF;
 SELECT jsonb_build_object('status',CASE WHEN p.status='pending' AND p.expires_at<=statement_timestamp() THEN 'expired' ELSE p.status END,
  'applied',p.applied_at IS NOT NULL,'version',p.reply#>'{widget,version}') INTO approval
 FROM serve.approval p WHERE p.workspace_id=run.workspace_id AND p.conversation_id=run.conversation_id
 AND p.user_id=(c->>'user_id')::uuid AND p.request#>>'{context,agent_run_id}'=rid::text ORDER BY p.created_at DESC LIMIT 1;
 RETURN jsonb_build_object('calls',calls,'guards',guards,'approval',approval);
END $$;
REVOKE ALL ON FUNCTION conv.record_answer_guard(jsonb,text,text),conv.stream_details(jsonb,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION conv.record_answer_guard(jsonb,text,text) TO rail_agent_writer;
GRANT EXECUTE ON FUNCTION conv.stream_details(jsonb,uuid) TO app_rw,rail_agent_writer;
RESET ROLE;
