-- S: host-injected scope, closed writer envelopes, immutable application snapshots.
-- All private helpers remain ungranted. No caller-supplied SQL or relation names.
CREATE FUNCTION serve._keys(p jsonb,allowed text[],required text[] DEFAULT '{}') RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF jsonb_typeof(p) IS DISTINCT FROM 'object' OR NOT p ?& required
 OR EXISTS(SELECT FROM jsonb_object_keys(p) k WHERE NOT k=ANY(allowed)) THEN
  RAISE EXCEPTION 'invalid writer fields' USING ERRCODE='22023';
 END IF;
 IF EXISTS(SELECT FROM unnest(required) k WHERE p->k='null'::jsonb) THEN
  RAISE EXCEPTION 'required writer field is null' USING ERRCODE='22023';
 END IF;
END $$;
CREATE FUNCTION serve._context(c jsonb,conversation_required boolean DEFAULT true) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM serve._keys(c,ARRAY['workspace_id','user_id','conversation_id','agent_run_id','task_id','turn_id',
  'tool_call_id','idempotency_key','origin','base_version','task','source_asof','system_asof'],ARRAY['workspace_id','user_id']);
 IF NOT EXISTS(SELECT FROM app.workspace WHERE id=(c->>'workspace_id')::uuid)
 OR NOT EXISTS(SELECT FROM app.user_account WHERE id=(c->>'user_id')::uuid AND status='active')
 OR (conversation_required AND c->>'conversation_id' IS NULL) THEN
  RAISE EXCEPTION 'scope refused' USING ERRCODE='42501';
 END IF;
 IF c->>'conversation_id' IS NOT NULL AND NOT EXISTS(SELECT FROM conv.conversation
  WHERE workspace_id=(c->>'workspace_id')::uuid AND id=(c->>'conversation_id')::uuid AND status<>'trashed') THEN
  RAISE EXCEPTION 'scope refused' USING ERRCODE='42501';
 END IF;
 IF c->>'agent_run_id' IS NOT NULL AND NOT EXISTS(SELECT FROM conv.agent_run
  WHERE workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid
  AND id=(c->>'agent_run_id')::uuid
  AND (c->>'task_id' IS NULL OR task_id=(c->>'task_id')::uuid)
  AND (c->>'turn_id' IS NULL OR task_id=(c->>'turn_id')::uuid)) THEN
  RAISE EXCEPTION 'run scope refused' USING ERRCODE='42501';
 END IF;
 IF c->>'tool_call_id' IS NOT NULL AND (c->>'agent_run_id' IS NULL OR NOT EXISTS(SELECT FROM conv.tool_call
  WHERE workspace_id=(c->>'workspace_id')::uuid AND agent_run_id=(c->>'agent_run_id')::uuid AND id=(c->>'tool_call_id')::uuid)) THEN
  RAISE EXCEPTION 'call scope refused' USING ERRCODE='42501';
 END IF;
END $$;
CREATE FUNCTION serve._insert(target regclass,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE cols text; result jsonb;
BEGIN
 IF target NOT IN ('serve.derived_result'::regclass,'serve.result_input'::regclass,'serve.widget_version'::regclass,
  'serve.report_version'::regclass,'serve.report_item'::regclass,'conv.message'::regclass,'conv.agent_run'::regclass,
  'conv.tool_call'::regclass,'conv.feedback'::regclass,'conv.signal'::regclass) THEN
  RAISE EXCEPTION 'private writer target refused' USING ERRCODE='42501';
 END IF;
 SELECT string_agg(format('%I',k),',' ORDER BY k) INTO cols FROM jsonb_object_keys(p) k;
 EXECUTE format('INSERT INTO %s (%s) SELECT %s FROM jsonb_populate_record(NULL::%s,$1) RETURNING to_jsonb(%s.*)',target,cols,cols,target,target)
 INTO result USING p;
 RETURN result;
END $$;
-- Cast timestamps/UUIDs through the table type, then compare each supplied field
-- exactly. JSON containment alone ignores array order and duplicate members.
CREATE FUNCTION serve._matches(stored jsonb,p jsonb,target regclass) RETURNS boolean
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE normalized jsonb;
BEGIN
 EXECUTE format('SELECT to_jsonb(jsonb_populate_record(NULL::%s,$1))',target) INTO normalized USING p;
 RETURN NOT EXISTS(SELECT FROM jsonb_object_keys(p) k WHERE stored->k IS DISTINCT FROM normalized->k);
END $$;
CREATE FUNCTION serve._digest(p jsonb) RETURNS text LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT encode(sha256(convert_to(p::text,'UTF8')),'hex')
$$;
CREATE FUNCTION serve._identity(c jsonb,purpose text) RETURNS uuid LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF nullif(btrim(c->>'idempotency_key'),'') IS NULL THEN
  RAISE EXCEPTION 'idempotency key required' USING ERRCODE='22023';
 END IF;
 RETURN md5(jsonb_build_array(purpose,c->>'workspace_id',c->>'conversation_id',c->>'idempotency_key')::text)::uuid;
END $$;

CREATE FUNCTION serve.save_result(c jsonb,p jsonb,inputs jsonb DEFAULT '[]') RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rowdata jsonb; old serve.derived_result; rid uuid; item jsonb; outrows integer;
BEGIN
 PERFORM serve._context(c);
 PERFORM serve._keys(p,ARRAY['kind','normalised_args','as_of','source_time_basis','engine_version','catalog_refs',
  'columns','status','output','output_artifact_sha','render_tables','row_count','coverage','warnings','refreshed_from_id'],
  ARRAY['kind','normalised_args','source_time_basis','engine_version','status','row_count']);
 IF c->>'source_asof' IS NULL OR c->>'system_asof' IS NULL OR jsonb_typeof(inputs) IS DISTINCT FROM 'array' THEN
  RAISE EXCEPTION 'resolved times and lineage required' USING ERRCODE='22023';
 END IF;
 IF p ? 'output' AND p->'output'<>'null'::jsonb THEN
  outrows:=CASE WHEN jsonb_typeof(p->'output')='array' THEN jsonb_array_length(p->'output') ELSE 1 END;
  IF (p->>'row_count')::integer<>outrows THEN RAISE EXCEPTION 'row_count differs from stored output' USING ERRCODE='22023'; END IF;
 END IF;
 rid:=serve._identity(c,'result');
 PERFORM pg_advisory_xact_lock(hashtextextended(rid::text,0));
 SELECT * INTO old FROM serve.derived_result WHERE id=rid;
 rowdata:=p||jsonb_build_object('workspace_id',c->'workspace_id','conversation_id',c->'conversation_id',
  'agent_run_id',c->'agent_run_id','tool_call_id',c->'tool_call_id','source_asof',c->'source_asof',
  'system_asof',c->'system_asof','engine','postgres','input_manifest_digest',serve._digest(inputs),
  'output_digest',serve._digest(coalesce(p->'output',p->'output_artifact_sha')));
 IF old.id IS NOT NULL THEN
  IF old.revoked_at IS NOT NULL THEN RAISE EXCEPTION 'handle revoked' USING ERRCODE='42501'; END IF;
  IF NOT serve._matches(to_jsonb(old),rowdata,'serve.derived_result') THEN RAISE EXCEPTION 'idempotency payload mismatch' USING ERRCODE='22023'; END IF;
  RETURN jsonb_build_object('id',old.id,'handle',old.handle);
 END IF;
 rowdata:=rowdata||jsonb_build_object('id',rid,'handle','h_'||replace(gen_random_uuid()::text,'-',''));
 rowdata:=serve._insert('serve.derived_result',rowdata);
 FOR item IN SELECT value FROM jsonb_array_elements(inputs) LOOP
  PERFORM serve._keys(item,ARRAY['output_row_key','output_column','input_record_id','role','decision_id','step_id'],
   ARRAY['output_row_key','output_column','input_record_id','role']);
  IF item->>'role'='link' AND NOT EXISTS(
   SELECT FROM fact.link_status_at((c->>'system_asof')::timestamptz) ls
   JOIN core.record r ON r.id=ls.assertion_id
   JOIN core.readings_at((c->>'system_asof')::timestamptz) rd ON rd.id=r.reading_id
   WHERE ls.assertion_id=(item->>'input_record_id')::uuid AND ls.decision_id=(item->>'decision_id')::uuid
    AND ls.status IN ('human_accepted','policy_accepted') AND r.state='present'
    AND r.known_from<=(c->>'source_asof')::timestamptz) THEN
   RAISE EXCEPTION 'link lineage requires the accepted decision at system time' USING ERRCODE='22023';
  END IF;
  -- The frozen plan adds these transitive roles; store their meaning explicitly.
  PERFORM serve._insert('serve.result_input',item||jsonb_build_object('workspace_id',c->'workspace_id','result_id',rid));
 END LOOP;
 RETURN jsonb_build_object('id',rid,'handle',rowdata->'handle');
END $$;
-- PD-H union; no new business table or change to the provider migration.
ALTER TABLE serve.result_input DROP CONSTRAINT result_input_role_check;
ALTER TABLE serve.result_input ADD CONSTRAINT result_input_role_check CHECK(role IN
 ('value','base','denominator','weight','corroboration','definition_context','link','member','endpoint','selection_context'));

CREATE FUNCTION serve.read_result(c jsonb,h text,page_offset integer DEFAULT 0,page_limit integer DEFAULT 10000) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r serve.derived_result; page jsonb; n integer;
BEGIN
 PERFORM serve._context(c);
 IF page_offset IS NULL OR page_limit IS NULL OR page_offset<0 OR page_limit<1 OR page_limit>10000 THEN
  RAISE EXCEPTION 'invalid page bounds' USING ERRCODE='22023';
 END IF;
 SELECT * INTO r FROM serve.derived_result WHERE handle=h AND workspace_id=(c->>'workspace_id')::uuid
  AND conversation_id=(c->>'conversation_id')::uuid AND revoked_at IS NULL;
 IF r.id IS NULL THEN RAISE EXCEPTION 'handle refused' USING ERRCODE='42501'; END IF;
 IF r.output_artifact_sha IS NOT NULL THEN
  RETURN to_jsonb(r)||jsonb_build_object('data',NULL,'complete',false,'next_offset',NULL,'limitations',jsonb_build_array('artifact_read_required'));
 END IF;
 IF jsonb_typeof(r.output)='array' THEN
  SELECT coalesce(jsonb_agg(value ORDER BY ord),'[]'),count(*) INTO page,n FROM (
   SELECT value,ord,sum(octet_length(value::text)+2) OVER(ORDER BY ord) AS bytes
   FROM jsonb_array_elements(r.output) WITH ORDINALITY a(value,ord)
   WHERE ord>page_offset AND ord<=page_offset::bigint+page_limit
  ) bounded WHERE bytes<=2097150;
  IF n=0 AND page_offset<r.row_count THEN
   RAISE EXCEPTION 'one result row exceeds the 2 MiB page limit' USING ERRCODE='54000';
  END IF;
 ELSE page:=CASE WHEN page_offset=0 THEN r.output ELSE '[]'::jsonb END; n:=CASE WHEN page_offset=0 THEN r.row_count ELSE 0 END;
 END IF;
 RETURN (to_jsonb(r)-'output')||jsonb_build_object('data',page,'page_count',n,'complete',page_offset+n>=r.row_count,
  'next_offset',CASE WHEN page_offset+n<r.row_count THEN page_offset+n ELSE NULL END);
END $$;
CREATE FUNCTION serve.result_lineage(c jsonb,h text) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE r jsonb; result jsonb;
BEGIN
 r:=serve.read_result(c,h,0,1);
 SELECT coalesce(jsonb_agg(to_jsonb(i) ORDER BY output_row_key,output_column,input_record_id,role),'[]') INTO result
 FROM serve.result_input i WHERE result_id=(r->>'id')::uuid;
 RETURN result;
END $$;
CREATE FUNCTION serve.create_widget(c jsonb,title text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE wid uuid;
BEGIN
 PERFORM serve._context(c);
 INSERT INTO serve.widget(workspace_id,created_by,title,origin_conversation_id)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,title,(c->>'conversation_id')::uuid) RETURNING id INTO wid;
 RETURN wid;
END $$;
CREATE FUNCTION serve.append_widget_version(c jsonb,wid uuid,base_version integer,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE prior serve.widget_version; old serve.widget_version; data jsonb; result jsonb;
BEGIN
 PERFORM serve._context(c);
 PERFORM serve._keys(p,ARRAY['edit_id','actor','summary','spec','schema_version','spec_hash','data_hash','metadata_hash','result_id',
  'operations','inverse_operations','coupled_updates','item_changes','reverts','diagnostics','fork_from_widget_id','fork_from_version'],
  ARRAY['edit_id','actor','summary','spec','schema_version','spec_hash','data_hash','metadata_hash']);
 IF base_version IS NULL OR base_version<0 OR (c->>'base_version' IS NOT NULL AND (c->>'base_version')::integer<>base_version)
 OR (p->>'schema_version')::integer<>2 THEN RAISE EXCEPTION 'invalid version envelope' USING ERRCODE='22023'; END IF;
 PERFORM 1 FROM serve.widget WHERE id=wid AND workspace_id=(c->>'workspace_id')::uuid
  AND (origin_conversation_id IS NULL OR origin_conversation_id=(c->>'conversation_id')::uuid) FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'widget scope refused' USING ERRCODE='42501'; END IF;
 data:=p||jsonb_build_object('workspace_id',c->'workspace_id','widget_id',wid,'version',base_version+1,
  'turn_id',c->'turn_id','agent_run_id',c->'agent_run_id','call_id',c->'tool_call_id','actor_id',c->'user_id','origin',c->'origin');
 SELECT * INTO old FROM serve.widget_version WHERE widget_id=wid
  AND (edit_id=(p->>'edit_id')::uuid OR (call_id IS NOT NULL AND call_id=(c->>'tool_call_id')::uuid)) ORDER BY version LIMIT 1;
 IF old.widget_id IS NOT NULL THEN
  IF NOT serve._matches(to_jsonb(old),data,'serve.widget_version') THEN RAISE EXCEPTION 'idempotency payload mismatch' USING ERRCODE='22023'; END IF;
  RETURN to_jsonb(old);
 END IF;
 SELECT * INTO prior FROM serve.widget_version WHERE widget_id=wid ORDER BY version DESC LIMIT 1;
 IF coalesce(prior.version,0)<>base_version THEN RAISE EXCEPTION 'stale widget base' USING ERRCODE='40001'; END IF;
 IF p->>'result_id' IS NOT NULL AND NOT EXISTS(SELECT FROM serve.derived_result WHERE id=(p->>'result_id')::uuid
  AND workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid AND revoked_at IS NULL) THEN
  RAISE EXCEPTION 'result scope refused' USING ERRCODE='42501';
 END IF;
 data:=data||jsonb_build_object('parent_version',prior.version,'parent_version_id',prior.widget_version_id);
 result:=serve._insert('serve.widget_version',data);
 RETURN result;
END $$;
CREATE FUNCTION serve.read_widget(c jsonb,wid uuid,ver integer DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 PERFORM serve._context(c);
 SELECT to_jsonb(v) INTO result FROM serve.widget w JOIN serve.widget_version v ON v.widget_id=w.id
 WHERE w.id=wid AND w.workspace_id=(c->>'workspace_id')::uuid
 AND (w.origin_conversation_id IS NULL OR w.origin_conversation_id=(c->>'conversation_id')::uuid)
 AND (ver IS NULL OR v.version=ver) ORDER BY v.version DESC LIMIT 1;
 IF result IS NULL THEN RAISE EXCEPTION 'widget scope refused' USING ERRCODE='42501'; END IF;
 RETURN result;
END $$;
CREATE FUNCTION serve.create_report(c jsonb,title text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rid uuid;
BEGIN
 PERFORM serve._context(c,false);
 INSERT INTO serve.report(workspace_id,created_by,title) VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,title) RETURNING id INTO rid;
 RETURN rid;
END $$;
CREATE FUNCTION serve.save_report_version(c jsonb,rid uuid,base_version integer,p jsonb,items jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE head integer; item jsonb; result jsonb;
BEGIN
 PERFORM serve._context(c,false);
 PERFORM serve._keys(p,ARRAY['actor','origin','name','note','links'],ARRAY['actor','origin']);
 IF jsonb_typeof(items) IS DISTINCT FROM 'array' OR base_version IS NULL OR base_version<0
 OR (p ? 'links' AND p->'links'<>'[]'::jsonb) THEN RAISE EXCEPTION 'invalid report snapshot' USING ERRCODE='22023'; END IF;
 PERFORM 1 FROM serve.report WHERE id=rid AND workspace_id=(c->>'workspace_id')::uuid FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'report scope refused' USING ERRCODE='42501'; END IF;
 SELECT coalesce(max(version),0) INTO head FROM serve.report_version WHERE report_id=rid;
 IF head<>base_version THEN RAISE EXCEPTION 'stale report base' USING ERRCODE='40001'; END IF;
 result:=serve._insert('serve.report_version',p||jsonb_build_object('workspace_id',c->'workspace_id','report_id',rid,
  'version',head+1,'parent_version',nullif(head,0),'actor_id',c->'user_id','layout_hash',serve._digest(items)));
 FOR item IN SELECT value FROM jsonb_array_elements(items) LOOP
  PERFORM serve._keys(item,ARRAY['item_key','kind','widget_id','widget_version','payload','layout','settings'],ARRAY['item_key','kind']);
  PERFORM serve._insert('serve.report_item',item||jsonb_build_object('workspace_id',c->'workspace_id','report_id',rid,'version',head+1));
 END LOOP;
 RETURN result;
END $$;
CREATE FUNCTION serve.read_report(c jsonb,rid uuid,ver integer DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb; items jsonb;
BEGIN
 PERFORM serve._context(c,false);
 SELECT to_jsonb(v) INTO result FROM serve.report_version v WHERE report_id=rid AND workspace_id=(c->>'workspace_id')::uuid
 AND (ver IS NULL OR version=ver) ORDER BY version DESC LIMIT 1;
 IF result IS NULL THEN RAISE EXCEPTION 'report scope refused' USING ERRCODE='42501'; END IF;
 SELECT coalesce(jsonb_agg(to_jsonb(i) ORDER BY item_key),'[]') INTO items FROM serve.report_item i
 WHERE report_id=rid AND version=(result->>'version')::integer;
 RETURN result||jsonb_build_object('items',items);
END $$;
CREATE FUNCTION conv.create_conversation(c jsonb,title text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cid uuid;
BEGIN
 PERFORM serve._context(c,false);
 INSERT INTO conv.conversation(workspace_id,created_by,title) VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,title) RETURNING id INTO cid;
 RETURN cid;
END $$;
CREATE FUNCTION conv.append_message(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old conv.message; data jsonb; next_seq integer;
BEGIN
 PERFORM serve._context(c);
 PERFORM serve._keys(p,ARRAY['role','parts','selection','answer_to','client_request_id'],ARRAY['role','parts','client_request_id']);
 PERFORM 1 FROM conv.conversation WHERE id=(c->>'conversation_id')::uuid FOR UPDATE;
 data:=p||jsonb_build_object('workspace_id',c->'workspace_id','conversation_id',c->'conversation_id',
  'agent_run_id',c->'agent_run_id','author_user_id',CASE WHEN p->>'role'='user' THEN c->'user_id' ELSE 'null'::jsonb END);
 SELECT * INTO old FROM conv.message WHERE workspace_id=(c->>'workspace_id')::uuid
  AND conversation_id=(c->>'conversation_id')::uuid AND client_request_id=p->>'client_request_id';
 IF old.id IS NOT NULL THEN
  IF NOT serve._matches(to_jsonb(old),data,'conv.message') THEN RAISE EXCEPTION 'message retry differs' USING ERRCODE='22023'; END IF;
  RETURN to_jsonb(old);
 END IF;
 SELECT coalesce(max(seq),0)+1 INTO next_seq FROM conv.message WHERE conversation_id=(c->>'conversation_id')::uuid;
 RETURN serve._insert('conv.message',data||jsonb_build_object('seq',next_seq));
END $$;
CREATE FUNCTION conv.append_user_message(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF p->>'role' IS DISTINCT FROM 'user' OR c->>'agent_run_id' IS NOT NULL THEN
  RAISE EXCEPTION 'web messages must be authored by the user' USING ERRCODE='42501';
 END IF;
 RETURN conv.append_message(c,p);
END $$;
CREATE FUNCTION conv.start_run(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old conv.agent_run; data jsonb; rid uuid;
BEGIN
 PERFORM serve._context(c-'agent_run_id'-'tool_call_id');
 PERFORM serve._keys(p,ARRAY['trigger_message_id','client_request_id','parent_run_id','model_profile','prompt_profile',
  'budget_profile','prefix_hash','prompt_manifest_version','runtime_version'],ARRAY['trigger_message_id','client_request_id',
  'model_profile','prompt_profile','budget_profile','prompt_manifest_version','runtime_version']);
 IF c->>'task_id' IS NULL THEN RAISE EXCEPTION 'task_id required' USING ERRCODE='22023'; END IF;
 PERFORM 1 FROM conv.conversation WHERE id=(c->>'conversation_id')::uuid FOR UPDATE;
 data:=p||jsonb_build_object('workspace_id',c->'workspace_id','conversation_id',c->'conversation_id','task_id',c->'task_id');
 SELECT * INTO old FROM conv.agent_run WHERE conversation_id=(c->>'conversation_id')::uuid AND client_request_id=p->>'client_request_id';
 IF old.id IS NOT NULL THEN
  IF NOT serve._matches(to_jsonb(old),data,'conv.agent_run') THEN RAISE EXCEPTION 'run retry differs' USING ERRCODE='22023'; END IF;
  RETURN to_jsonb(old);
 END IF;
 rid:=coalesce((c->>'agent_run_id')::uuid,gen_random_uuid());
 RETURN serve._insert('conv.agent_run',data||jsonb_build_object('id',rid,'status','running'));
END $$;
-- One controlled running -> terminal transition. Private guard never authorizes
-- arbitrary UPDATE, DELETE or TRUNCATE, including empty statements.
CREATE FUNCTION conv._run_transition_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF current_user<>'data_owner' OR TG_OP<>'UPDATE' THEN
  RAISE EXCEPTION 'immutable run' USING ERRCODE='55000';
 END IF;
 IF TG_LEVEL='STATEMENT' THEN RETURN NULL; END IF;
 IF OLD.status<>'running' OR NEW.status='running' OR NEW.finished_at IS NULL
 OR (to_jsonb(OLD)-ARRAY['status','terminal_reason','route_plans','task_state_after','totals','trace_artifact_sha','final_message_id','finished_at'])
 IS DISTINCT FROM (to_jsonb(NEW)-ARRAY['status','terminal_reason','route_plans','task_state_after','totals','trace_artifact_sha','final_message_id','finished_at']) THEN
  RAISE EXCEPTION 'invalid run transition' USING ERRCODE='55000';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER reject_change ON conv.agent_run;
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON conv.agent_run FOR EACH STATEMENT EXECUTE FUNCTION conv._run_transition_guard();
CREATE TRIGGER run_transition BEFORE UPDATE ON conv.agent_run FOR EACH ROW EXECUTE FUNCTION conv._run_transition_guard();
CREATE FUNCTION conv.finish_run(c jsonb,rid uuid,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old conv.agent_run; newrow conv.agent_run;
BEGIN
 PERFORM serve._context(c);
 PERFORM serve._keys(p,ARRAY['status','terminal_reason','route_plans','task_state_after','totals','trace_artifact_sha','final_message_id'],ARRAY['status']);
 IF p->>'status'='running' THEN RAISE EXCEPTION 'terminal status required' USING ERRCODE='22023'; END IF;
 SELECT * INTO old FROM conv.agent_run WHERE id=rid AND workspace_id=(c->>'workspace_id')::uuid
  AND conversation_id=(c->>'conversation_id')::uuid FOR UPDATE;
 IF old.id IS NULL THEN RAISE EXCEPTION 'run scope refused' USING ERRCODE='42501'; END IF;
 IF old.status<>'running' THEN
  IF NOT serve._matches(to_jsonb(old),p,'conv.agent_run') THEN RAISE EXCEPTION 'terminal retry differs' USING ERRCODE='22023'; END IF;
  RETURN to_jsonb(old);
 END IF;
 newrow:=jsonb_populate_record(old,p);
 UPDATE conv.agent_run SET status=newrow.status,terminal_reason=newrow.terminal_reason,route_plans=newrow.route_plans,
 task_state_after=newrow.task_state_after,totals=newrow.totals,trace_artifact_sha=newrow.trace_artifact_sha,
 final_message_id=newrow.final_message_id,finished_at=clock_timestamp() WHERE id=rid RETURNING * INTO newrow;
 RETURN to_jsonb(newrow);
END $$;
CREATE FUNCTION conv.record_tool_call(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE data jsonb; old conv.tool_call; h text; rid uuid;
BEGIN
 PERFORM serve._context(c-'tool_call_id');
 PERFORM serve._keys(p,ARRAY['seq','attempt_no','mcp_server','tool_name','contract_version','args','allowed','prerequisites_checked',
  'status','error_code','repair_of_id','handles_in','handles_out','evidence_ids','rows_returned','bytes_returned','truncated','as_of','started_at','finished_at'],
  ARRAY['seq','attempt_no','mcp_server','tool_name','contract_version','args','allowed','status']);
 IF c->>'agent_run_id' IS NULL OR c->>'system_asof' IS NULL THEN RAISE EXCEPTION 'run and system time required' USING ERRCODE='22023'; END IF;
 PERFORM 1 FROM conv.agent_run WHERE id=(c->>'agent_run_id')::uuid FOR UPDATE;
 FOR h IN SELECT jsonb_array_elements_text(coalesce(p->'handles_in','[]')||coalesce(p->'handles_out','[]')) LOOP
  PERFORM serve.read_result(c-'tool_call_id',h,0,1);
 END LOOP;
 data:=p||jsonb_build_object('workspace_id',c->'workspace_id','agent_run_id',c->'agent_run_id',
  'args_digest',serve._digest(p->'args'),'system_asof',c->'system_asof');
 SELECT * INTO old FROM conv.tool_call WHERE agent_run_id=(c->>'agent_run_id')::uuid
 AND seq=(p->>'seq')::integer AND attempt_no=(p->>'attempt_no')::integer;
 IF old.id IS NOT NULL THEN
  IF NOT serve._matches(to_jsonb(old),data,'conv.tool_call') THEN RAISE EXCEPTION 'tool retry differs' USING ERRCODE='22023'; END IF;
  RETURN to_jsonb(old);
 END IF;
 rid:=coalesce((c->>'tool_call_id')::uuid,gen_random_uuid());
 RETURN serve._insert('conv.tool_call',data||jsonb_build_object('id',rid));
END $$;
CREATE FUNCTION conv.record_feedback(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE m conv.message; pin jsonb; target text;
BEGIN
 PERFORM serve._context(c);
 PERFORM serve._keys(p,ARRAY['message_id','polarity','reason_tags','text','target_kind','target_id','widget_versions_shown'],
 ARRAY['message_id','polarity','target_kind','target_id','widget_versions_shown']);
 IF p ? 'reason_tags' THEN
  IF jsonb_typeof(p->'reason_tags') IS DISTINCT FROM 'array' THEN RAISE EXCEPTION 'invalid reason tags' USING ERRCODE='22023'; END IF;
  IF EXISTS(SELECT FROM jsonb_array_elements(p->'reason_tags') tag
   WHERE jsonb_typeof(tag)<>'string' OR NOT (tag#>>'{}')=ANY(ARRAY['wrong_number','wrong_source','missing_data','slow','unclear','other'])) THEN
   RAISE EXCEPTION 'unknown feedback reason tag' USING ERRCODE='22023';
  END IF;
 END IF;
 SELECT * INTO m FROM conv.message WHERE id=(p->>'message_id')::uuid AND workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid;
 IF m.id IS NULL THEN RAISE EXCEPTION 'message scope refused' USING ERRCODE='42501'; END IF;
 target:=p->>'target_id';
 IF (p->>'target_kind'='message' AND target<>m.id::text)
 OR (p->>'target_kind'='part' AND NOT EXISTS(SELECT FROM jsonb_array_elements(m.parts) part WHERE part->>'part_id'=target)) THEN
  RAISE EXCEPTION 'feedback target missing' USING ERRCODE='22023';
 END IF;
 IF jsonb_typeof(p->'widget_versions_shown') IS DISTINCT FROM 'array' THEN RAISE EXCEPTION 'invalid widget pins' USING ERRCODE='22023'; END IF;
 FOR pin IN SELECT value FROM jsonb_array_elements(p->'widget_versions_shown') LOOP
  PERFORM serve._keys(pin,ARRAY['widget_id','version'],ARRAY['widget_id','version']);
  PERFORM serve.read_widget(c,(pin->>'widget_id')::uuid,(pin->>'version')::integer);
 END LOOP;
 IF p->>'target_kind'='widget_version' AND NOT EXISTS(SELECT FROM serve.widget_version v
  JOIN serve.widget w ON w.id=v.widget_id WHERE v.widget_version_id::text=target AND w.workspace_id=(c->>'workspace_id')::uuid
  AND (w.origin_conversation_id IS NULL OR w.origin_conversation_id=(c->>'conversation_id')::uuid)
  AND p->'widget_versions_shown' @> jsonb_build_array(jsonb_build_object('widget_id',w.id,'version',v.version))) THEN
  RAISE EXCEPTION 'feedback version was not shown' USING ERRCODE='22023';
 END IF;
 RETURN serve._insert('conv.feedback',p||jsonb_build_object('workspace_id',c->'workspace_id','conversation_id',c->'conversation_id',
  'agent_run_id',m.agent_run_id,'user_id',c->'user_id','created_at',clock_timestamp()));
END $$;
CREATE FUNCTION acq.request_fetch(c jsonb,link uuid,request uuid,reason text DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old acq.fetch_request; proc ops.processor; rid uuid; fid uuid; seq bigint;
BEGIN
 PERFORM serve._context(c,false);
 IF link IS NULL OR request IS NULL OR NOT EXISTS(SELECT FROM acq.link_ref WHERE link_id=link) THEN
  RAISE EXCEPTION 'unregistered link refused' USING ERRCODE='42501';
 END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(request::text,0));
 SELECT * INTO old FROM acq.fetch_request WHERE request_id=request;
 IF old.id IS NOT NULL THEN
  IF old.workspace_id<>(c->>'workspace_id')::uuid OR old.conversation_id IS DISTINCT FROM (c->>'conversation_id')::uuid
   OR old.link_id<>link OR old.requested_by_user_id<>(c->>'user_id')::uuid THEN
   RAISE EXCEPTION 'request scope refused' USING ERRCODE='42501';
  END IF;
  IF old.reason IS DISTINCT FROM reason THEN RAISE EXCEPTION 'request retry differs' USING ERRCODE='22023'; END IF;
  RETURN to_jsonb(old);
 END IF;
 SELECT * INTO proc FROM ops.processor WHERE processor_key='acq.fetch@1';
 IF proc.processor_key IS NOT NULL THEN
  rid:=gen_random_uuid();
  INSERT INTO ops.run(id,root_run_id,processor_key,workspace_id,trigger,requested_by_kind,requested_by_user_id,
   conversation_id,agent_run_id,turn_id,request_id,lane,queue_key,priority,idempotency_key,payload,max_attempts)
  VALUES(rid,rid,proc.processor_key,(c->>'workspace_id')::uuid,'on_request','user',(c->>'user_id')::uuid,
   (c->>'conversation_id')::uuid,(c->>'agent_run_id')::uuid,(c->>'turn_id')::uuid,request,proc.lane,proc.queue_key,100,
   'fetch-request:'||request::text,jsonb_build_object('link_id',link),proc.max_attempts);
  INSERT INTO ops.run_event(run_id,root_run_id,workspace_id,conversation_id,turn_id,kind,data)
  VALUES(rid,rid,(c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,(c->>'turn_id')::uuid,'queued','{}') RETURNING ops.run_event.seq INTO seq;
  PERFORM pg_notify('ops_run_event',seq::text);
 END IF;
 INSERT INTO acq.fetch_request(request_id,link_id,reason,workspace_id,conversation_id,requested_by_kind,requested_by_user_id,root_run_id,refusal_code)
 VALUES(request,link,reason,(c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,'user',(c->>'user_id')::uuid,rid,
 CASE WHEN rid IS NULL THEN 'processor_unavailable' END) RETURNING * INTO old;
 RETURN to_jsonb(old);
END $$;
CREATE FUNCTION acq.fetch_status(c jsonb,request uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 PERFORM serve._context(c,false);
 SELECT to_jsonb(f)||jsonb_build_object('run_status',r.status,'result',r.result) INTO result
 FROM acq.fetch_request f LEFT JOIN ops.run r ON r.id=f.root_run_id
 WHERE f.request_id=request AND f.workspace_id=(c->>'workspace_id')::uuid
 AND f.conversation_id IS NOT DISTINCT FROM (c->>'conversation_id')::uuid;
 IF result IS NULL THEN RAISE EXCEPTION 'request scope refused' USING ERRCODE='42501'; END IF;
 RETURN result;
END $$;
CREATE FUNCTION conv.record_signal(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rid uuid; old conv.signal; data jsonb;
BEGIN
 PERFORM serve._context(c);
 PERFORM serve._keys(p,ARRAY['name','message_id','widget_version_id','trace_id','span_id','runtime_version','prefix_hash','model_profile','details'],ARRAY['name','details']);
 IF NOT p->>'name'=ANY(ARRAY['router.classifier_used','router.low_margin','router.classifier_invalid','router.corrected',
  'model.policy_rejected','model.repair_needed','model.repair_failed','model.reformulation','model.no_progress','model.loop_detected',
  'model.unbound_number','model.citation_outside_evidence','answer.check_failed','answer.fallback_built','answer.partial',
  'data.link_unreviewed','data.excerpt_only','data.coverage_conflict','tool.source_failed','cache.miss_unexpected',
  'feedback.dislike','feedback.text','user.rephrase','user.correction','user.undo_after_agent','user.manual_override',
  'admin.flagged','eval.case_failed','eval.judge_human_disagree','review.auto_reversed','review.blocking_miss','review.item_invalid']) THEN
  RAISE EXCEPTION 'unknown signal name' USING ERRCODE='22023';
 END IF;
 IF p->>'message_id' IS NOT NULL AND NOT EXISTS(SELECT FROM conv.message WHERE id=(p->>'message_id')::uuid
  AND workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid) THEN
  RAISE EXCEPTION 'signal message scope refused' USING ERRCODE='42501';
 END IF;
 IF p->>'widget_version_id' IS NOT NULL AND NOT EXISTS(SELECT FROM serve.widget_version v JOIN serve.widget w ON w.id=v.widget_id
  WHERE v.widget_version_id=(p->>'widget_version_id')::uuid AND w.workspace_id=(c->>'workspace_id')::uuid
  AND (w.origin_conversation_id IS NULL OR w.origin_conversation_id=(c->>'conversation_id')::uuid)) THEN
  RAISE EXCEPTION 'signal version scope refused' USING ERRCODE='42501';
 END IF;
 rid:=serve._identity(c,'signal:'||(p->>'name'));
 PERFORM pg_advisory_xact_lock(hashtextextended(rid::text,0));
 data:=p||jsonb_build_object('workspace_id',c->'workspace_id','conversation_id',c->'conversation_id',
  'agent_run_id',c->'agent_run_id','tool_call_id',c->'tool_call_id');
 SELECT * INTO old FROM conv.signal WHERE id=rid;
 IF old.id IS NOT NULL THEN
  IF NOT serve._matches(to_jsonb(old),data,'conv.signal') THEN RAISE EXCEPTION 'signal retry differs' USING ERRCODE='22023'; END IF;
  RETURN to_jsonb(old);
 END IF;
 RETURN serve._insert('conv.signal',data||jsonb_build_object('id',rid));
END $$;
-- Function owners are non-login. Harden all S entry points and helpers explicitly.
DO $$ DECLARE f record; BEGIN
 FOR f IN SELECT p.oid::regprocedure AS signature FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
 WHERE n.nspname IN ('serve','conv') OR (n.nspname='acq' AND p.proname IN ('request_fetch','fetch_status')) LOOP
  EXECUTE format('ALTER FUNCTION %s OWNER TO data_owner',f.signature);
  EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC',f.signature);
 END LOOP;
END $$;
-- Administrative lifecycle exceptions affect only status/revocation metadata.
-- Purge is deliberately unavailable until after grading; evidence is never deleted.
CREATE FUNCTION serve._admin_transition_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE permitted text[];
BEGIN
 IF current_user<>'data_owner' OR TG_OP<>'UPDATE' THEN RAISE EXCEPTION 'immutable snapshot' USING ERRCODE='55000'; END IF;
 IF TG_LEVEL='STATEMENT' THEN RETURN NULL; END IF;
 permitted:=CASE TG_TABLE_NAME WHEN 'derived_result' THEN ARRAY['revoked_at']
  WHEN 'conversation' THEN ARRAY['status','trashed_by','trashed_at'] END;
 IF (to_jsonb(OLD)-permitted) IS DISTINCT FROM (to_jsonb(NEW)-permitted)
 OR (TG_TABLE_NAME='derived_result' AND (to_jsonb(OLD)->>'revoked_at' IS NOT NULL OR to_jsonb(NEW)->>'revoked_at' IS NULL))
 OR (TG_TABLE_NAME='conversation' AND (to_jsonb(OLD)->>'status'='trashed' OR to_jsonb(NEW)->>'status'<>'trashed'
   OR to_jsonb(NEW)->>'trashed_by' IS NULL OR to_jsonb(NEW)->>'trashed_at' IS NULL)) THEN
  RAISE EXCEPTION 'invalid admin transition' USING ERRCODE='55000';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER reject_change ON serve.derived_result;
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON serve.derived_result FOR EACH STATEMENT EXECUTE FUNCTION serve._admin_transition_guard();
CREATE TRIGGER admin_transition BEFORE UPDATE ON serve.derived_result FOR EACH ROW EXECUTE FUNCTION serve._admin_transition_guard();
DROP TRIGGER reject_change ON conv.conversation;
CREATE TRIGGER reject_change BEFORE UPDATE OR DELETE OR TRUNCATE ON conv.conversation FOR EACH STATEMENT EXECUTE FUNCTION serve._admin_transition_guard();
CREATE TRIGGER admin_transition BEFORE UPDATE ON conv.conversation FOR EACH ROW EXECUTE FUNCTION serve._admin_transition_guard();
CREATE FUNCTION admin._lifecycle(c jsonb,action_name text,target text,request uuid,reason text) RETURNS jsonb
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE old ops.admin_action; result jsonb; cid uuid;
BEGIN
 -- A retry must remain possible after trashing. Independently check the workspace
 -- and active admin; do not re-open the conversation through an ordinary reader.
 IF NOT EXISTS(SELECT FROM app.workspace WHERE id=(c->>'workspace_id')::uuid)
 OR NOT EXISTS(SELECT FROM app.user_account WHERE id=(c->>'user_id')::uuid AND platform_role='admin' AND status='active') THEN
  RAISE EXCEPTION 'admin scope refused' USING ERRCODE='42501';
 END IF;
 IF request IS NULL OR nullif(btrim(reason),'') IS NULL THEN RAISE EXCEPTION 'request and reason required' USING ERRCODE='22023'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(request::text,0));
 SELECT * INTO old FROM ops.admin_action WHERE workspace_id=(c->>'workspace_id')::uuid AND request_id=request;
 IF old.id IS NOT NULL THEN
  IF old.action<>action_name OR old.target_id<>target OR old.actor_user_id<>(c->>'user_id')::uuid OR old.reason IS DISTINCT FROM reason THEN
   RAISE EXCEPTION 'admin retry differs' USING ERRCODE='22023';
  END IF;
  RETURN old.result;
 END IF;
 IF action_name='revoke_handle' THEN
  UPDATE serve.derived_result SET revoked_at=clock_timestamp() WHERE workspace_id=(c->>'workspace_id')::uuid
   AND handle=target AND revoked_at IS NULL RETURNING jsonb_build_object('handle',handle,'revoked_at',revoked_at) INTO result;
 ELSIF action_name='trash_conversation' THEN
  UPDATE conv.conversation SET status='trashed',trashed_at=clock_timestamp(),trashed_by=(c->>'user_id')::uuid
   WHERE workspace_id=(c->>'workspace_id')::uuid AND id=target::uuid AND status<>'trashed'
   RETURNING jsonb_build_object('conversation_id',id,'status',status) INTO result;
 ELSE RAISE EXCEPTION 'unsupported admin action' USING ERRCODE='22023'; END IF;
 IF result IS NULL THEN RAISE EXCEPTION 'admin target unavailable' USING ERRCODE='42501'; END IF;
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,reason,result)
 VALUES((c->>'workspace_id')::uuid,(c->>'user_id')::uuid,action_name,
  CASE WHEN action_name='revoke_handle' THEN 'handle' ELSE 'conversation' END,target,request,reason,result);
 RETURN result;
END $$;
CREATE FUNCTION admin.revoke_handle(c jsonb,handle text,request uuid,reason text) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT admin._lifecycle(c,'revoke_handle',handle,request,reason)
$$;
CREATE FUNCTION admin.trash_conversation(c jsonb,cid uuid,request uuid,reason text) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT admin._lifecycle(c,'trash_conversation',cid::text,request,reason)
$$;
ALTER FUNCTION serve._admin_transition_guard() OWNER TO data_owner;
ALTER FUNCTION admin._lifecycle(jsonb,text,text,uuid,text) OWNER TO data_owner;
ALTER FUNCTION admin.revoke_handle(jsonb,text,uuid,text) OWNER TO data_owner;
ALTER FUNCTION admin.trash_conversation(jsonb,uuid,uuid,text) OWNER TO data_owner;
REVOKE ALL ON FUNCTION serve._admin_transition_guard(),admin._lifecycle(jsonb,text,text,uuid,text),
 admin.revoke_handle(jsonb,text,uuid,text),admin.trash_conversation(jsonb,uuid,uuid,text) FROM PUBLIC;
