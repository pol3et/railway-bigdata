-- E1 skill attribution uses existing run columns; no tables or columns added.
SET LOCAL ROLE data_owner;
CREATE OR REPLACE FUNCTION conv._run_transition_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF current_user<>'data_owner' OR TG_OP<>'UPDATE' THEN
  RAISE EXCEPTION 'immutable run' USING ERRCODE='55000';
 END IF;
 IF TG_LEVEL='STATEMENT' THEN RETURN NULL; END IF;
 -- E1 permits only attribution metadata during a running run. The scoped
 -- writer below restricts replacements to the pre-model statistics binding.
 IF OLD.status='running' AND NEW.status='running' AND NEW.finished_at IS NULL
 AND (to_jsonb(OLD)-ARRAY['route_plans','prompt_profile','budget_profile','prompt_manifest_version'])
 IS NOT DISTINCT FROM (to_jsonb(NEW)-ARRAY['route_plans','prompt_profile','budget_profile','prompt_manifest_version'])
 THEN RETURN NEW; END IF;
 IF OLD.status<>'running' OR NEW.status='running' OR NEW.finished_at IS NULL
 OR (to_jsonb(OLD)-ARRAY['status','terminal_reason','route_plans','task_state_after','totals','trace_artifact_sha','final_message_id','finished_at'])
 IS DISTINCT FROM (to_jsonb(NEW)-ARRAY['status','terminal_reason','route_plans','task_state_after','totals','trace_artifact_sha','final_message_id','finished_at']) THEN
  RAISE EXCEPTION 'invalid run transition' USING ERRCODE='55000';
 END IF;
 RETURN NEW;
END $$;


CREATE FUNCTION conv.record_skill_selection(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old conv.agent_run; selection jsonb;
BEGIN
 PERFORM serve._context(c);
 PERFORM serve._keys(p,ARRAY['selection','prompt_profile','budget_profile','prompt_manifest_version'],
  ARRAY['selection','prompt_profile','budget_profile','prompt_manifest_version']);
 selection:=p->'selection';
 PERFORM serve._keys(selection,ARRAY['skill_id','skill_version','skill_digest','registry_digest','selected_by','rule',
  'shortlist','rule_margin','classifier_used','ambiguity','decision','chain_index','first_tool_seq','last_tool_seq'],
  ARRAY['skill_id','skill_version','skill_digest','registry_digest','selected_by','rule','shortlist',
  'classifier_used','decision','chain_index']);
 IF NOT coalesce((selection->>'skill_id')~'^[a-z][a-z0-9-]{0,63}$',false)
 OR NOT coalesce((selection->>'skill_version')~'^[0-9]+[.][0-9]+$',false)
 OR NOT coalesce((selection->>'skill_digest')~'^[0-9a-f]{64}$',false)
 OR NOT coalesce((selection->>'registry_digest')~'^[0-9a-f]{64}$',false)
 OR selection->>'registry_digest' IS DISTINCT FROM p->>'prompt_manifest_version'
 OR selection->>'selected_by' NOT IN ('direct','pending','rule')
 OR selection->>'decision' NOT IN ('proceed','refuse')
 OR selection->'classifier_used' IS DISTINCT FROM 'false'::jsonb
 OR selection->'chain_index' IS DISTINCT FROM '0'::jsonb
 OR selection->'shortlist' IS DISTINCT FROM '[]'::jsonb
 OR selection->'rule_margin' IS DISTINCT FROM 'null'::jsonb
 OR selection->'ambiguity' IS DISTINCT FROM 'null'::jsonb
 OR selection->'first_tool_seq' IS DISTINCT FROM 'null'::jsonb
 OR selection->'last_tool_seq' IS DISTINCT FROM 'null'::jsonb
 OR p->>'prompt_profile' NOT IN ('evidence','edit') OR p->>'budget_profile'<>'standard' THEN
  RAISE EXCEPTION 'invalid skill selection' USING ERRCODE='22023';
 END IF;
 SELECT * INTO old FROM conv.agent_run WHERE id=(c->>'agent_run_id')::uuid
  AND workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid
  AND task_id=(c->>'task_id')::uuid FOR UPDATE;
 IF old.id IS NULL THEN RAISE EXCEPTION 'skill run scope refused' USING ERRCODE='42501'; END IF;
 IF old.status<>'running' THEN RAISE EXCEPTION 'skill run has ended' USING ERRCODE='55000'; END IF;
 IF old.route_plans=jsonb_build_array(selection) AND old.prompt_profile=p->>'prompt_profile'
  AND old.budget_profile=p->>'budget_profile' AND old.prompt_manifest_version=p->>'prompt_manifest_version' THEN
  RETURN to_jsonb(old);
 END IF;
 IF jsonb_array_length(old.route_plans)>0 AND NOT (
  jsonb_array_length(old.route_plans)=1 AND old.route_plans->0->>'skill_id'='stats-compare'
  AND selection->>'skill_id'='stats-lookup'
  AND ((old.route_plans->0)-ARRAY['skill_id','skill_version','skill_digest'])
      IS NOT DISTINCT FROM (selection-ARRAY['skill_id','skill_version','skill_digest'])
  AND old.prompt_profile=p->>'prompt_profile' AND old.budget_profile=p->>'budget_profile'
  AND old.prompt_manifest_version=p->>'prompt_manifest_version') THEN
  RAISE EXCEPTION 'skill selection is already pinned' USING ERRCODE='22023';
 END IF;
 IF EXISTS(SELECT FROM ops.model_call WHERE agent_run_id=old.id)
 OR (jsonb_array_length(old.route_plans)>0 AND EXISTS(
  SELECT FROM conv.tool_call WHERE agent_run_id=old.id AND tool_name NOT IN ('snapshot','request_scope'))) THEN
  RAISE EXCEPTION 'skill selection must precede execution' USING ERRCODE='22023';
 END IF;
 UPDATE conv.agent_run SET route_plans=jsonb_build_array(selection),prompt_profile=p->>'prompt_profile',
  budget_profile=p->>'budget_profile',prompt_manifest_version=p->>'prompt_manifest_version'
  WHERE id=old.id RETURNING * INTO old;
 RETURN to_jsonb(old);
END $$;
REVOKE ALL ON FUNCTION conv.record_skill_selection(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION conv.record_skill_selection(jsonb,jsonb) TO rail_agent_writer;

CREATE OR REPLACE FUNCTION conv.finish_run(c jsonb,rid uuid,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old conv.agent_run; newrow conv.agent_run;
BEGIN
 PERFORM serve._context(c);
 PERFORM serve._keys(p,ARRAY['status','terminal_reason','route_plans','task_state_after','totals','trace_artifact_sha','final_message_id'],ARRAY['status']);
 IF p->>'status'='running' THEN RAISE EXCEPTION 'terminal status required' USING ERRCODE='22023'; END IF;
 SELECT * INTO old FROM conv.agent_run WHERE id=rid AND workspace_id=(c->>'workspace_id')::uuid
  AND conversation_id=(c->>'conversation_id')::uuid FOR UPDATE;
 IF old.id IS NULL THEN RAISE EXCEPTION 'run scope refused' USING ERRCODE='42501'; END IF;
 -- The stream host, CLI and evaluation adapter all close through this writer.
 -- Attribution survives cancellation/lease recovery and has actual tool ranges.
 -- Older terminal route-plan rows retain their original retry semantics.
 IF jsonb_array_length(old.route_plans)=1 AND old.route_plans->0 ? 'skill_id' THEN
  p:=p||jsonb_build_object('route_plans',(SELECT jsonb_agg(entry||jsonb_build_object(
   'decision',CASE WHEN p->>'status'='needs_input' THEN 'ask'
                   WHEN p->>'status'='refused' THEN 'refuse' ELSE entry->>'decision' END,
   'first_tool_seq',(SELECT min(seq) FROM conv.tool_call WHERE agent_run_id=rid),
   'last_tool_seq',(SELECT max(seq) FROM conv.tool_call WHERE agent_run_id=rid)))
   FROM jsonb_array_elements(old.route_plans) AS entry));
 END IF;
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

RESET ROLE;
