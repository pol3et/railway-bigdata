-- Extend the frozen wave-2 attribution contract without changing run identity,
-- clocks, admission budgets or role grants. Assigned by planner ruling R2.
SET LOCAL ROLE data_owner;

ALTER TABLE conv.agent_run DROP CONSTRAINT agent_run_prompt_profile_check;
ALTER TABLE conv.agent_run ADD CONSTRAINT agent_run_prompt_profile_check
 CHECK (prompt_profile IN ('evidence','edit','planning'));

CREATE OR REPLACE FUNCTION conv.record_skill_selection(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old conv.agent_run; selection jsonb; plans jsonb; switched boolean:=false;
        receipt conv.tool_call; first_seq integer;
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
 OR NOT coalesce(selection->>'selected_by' IN ('direct','pending','rule'),false)
 OR NOT coalesce(selection->>'decision' IN ('proceed','refuse'),false)
 OR selection->'classifier_used' IS DISTINCT FROM 'false'::jsonb
 OR NOT coalesce(selection->'chain_index' IN ('0'::jsonb,'1'::jsonb),false)
 OR selection->'shortlist' IS DISTINCT FROM '[]'::jsonb
 OR selection->'rule_margin' IS DISTINCT FROM 'null'::jsonb
 OR selection->'ambiguity' IS DISTINCT FROM 'null'::jsonb
 OR selection->'first_tool_seq' IS DISTINCT FROM 'null'::jsonb
 OR selection->'last_tool_seq' IS DISTINCT FROM 'null'::jsonb
 OR NOT coalesce(p->>'prompt_profile' IN ('evidence','edit','planning'),false)
 OR p->>'budget_profile' IS DISTINCT FROM 'standard'
 OR ((selection->>'skill_id'='statistics') IS DISTINCT FROM (p->>'prompt_profile'='planning')) THEN
  RAISE EXCEPTION 'invalid skill selection' USING ERRCODE='22023';
 END IF;
 SELECT * INTO old FROM conv.agent_run WHERE id=(c->>'agent_run_id')::uuid
  AND workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid
  AND task_id=(c->>'task_id')::uuid FOR UPDATE;
 IF old.id IS NULL THEN RAISE EXCEPTION 'skill run scope refused' USING ERRCODE='42501'; END IF;
 IF old.status<>'running' THEN RAISE EXCEPTION 'skill run has ended' USING ERRCODE='55000'; END IF;
 IF old.route_plans->-1=selection AND old.prompt_profile=p->>'prompt_profile'
  AND old.budget_profile=p->>'budget_profile' AND old.prompt_manifest_version=p->>'prompt_manifest_version' THEN
  RETURN to_jsonb(old);
 END IF;
 plans:=jsonb_build_array(selection);
 IF selection->'chain_index'='1'::jsonb THEN
  IF jsonb_array_length(old.route_plans)<>1 OR old.route_plans->0->>'skill_id'<>'statistics'
   OR old.route_plans->0->'chain_index'<>'0'::jsonb OR old.prompt_profile<>'planning'
   OR selection->>'skill_id'<>'widget-edit' OR selection->>'selected_by'<>'rule'
   OR selection->>'rule' IS DISTINCT FROM 'statistics.wrong_skill'
   OR selection->>'decision'<>'proceed' OR p->>'prompt_profile'<>'edit'
   OR old.budget_profile<>p->>'budget_profile' OR old.prompt_manifest_version<>p->>'prompt_manifest_version' THEN
   RAISE EXCEPTION 'only the first statistics preflight may switch to editing' USING ERRCODE='22023';
  END IF;
  SELECT * INTO receipt FROM conv.tool_call WHERE id=(c->>'tool_call_id')::uuid
   AND workspace_id=old.workspace_id AND agent_run_id=old.id
   AND tool_name='wrong_skill' AND allowed AND status='ok'
   AND args='{"skill_id":"widget-edit"}'::jsonb;
  IF receipt.id IS NULL
   OR EXISTS(SELECT FROM conv.tool_call WHERE agent_run_id=old.id AND id<>receipt.id
             AND tool_name NOT IN ('snapshot','request_scope'))
   OR receipt.seq<>(SELECT max(seq) FROM conv.tool_call WHERE agent_run_id=old.id)
   OR (SELECT count(*) FROM ops.model_call WHERE agent_run_id=old.id)<>1
   OR NOT EXISTS(SELECT FROM ops.model_call WHERE agent_run_id=old.id AND workspace_id=old.workspace_id
                 AND status='ok' AND usage_known AND role_label IN ('analyst','eval.case')
                 AND prompt_version='skill:statistics@'||(old.route_plans->0->>'skill_version')) THEN
   RAISE EXCEPTION 'a checked first-phase wrong_skill receipt is required' USING ERRCODE='22023';
  END IF;
  SELECT min(seq) INTO first_seq FROM conv.tool_call WHERE agent_run_id=old.id;
  plans:=jsonb_build_array((old.route_plans->0)||jsonb_build_object(
      'first_tool_seq',first_seq,'last_tool_seq',receipt.seq),selection);
  switched:=true;
 ELSIF jsonb_array_length(old.route_plans)>0 AND NOT (
  jsonb_array_length(old.route_plans)=1 AND old.route_plans->0->>'skill_id'='stats-compare'
  AND selection->>'skill_id'='stats-lookup'
  AND ((old.route_plans->0)-ARRAY['skill_id','skill_version','skill_digest'])
      IS NOT DISTINCT FROM (selection-ARRAY['skill_id','skill_version','skill_digest'])
  AND old.prompt_profile=p->>'prompt_profile' AND old.budget_profile=p->>'budget_profile'
  AND old.prompt_manifest_version=p->>'prompt_manifest_version') THEN
  RAISE EXCEPTION 'skill selection is already pinned' USING ERRCODE='22023';
 END IF;
 IF NOT switched AND (EXISTS(SELECT FROM ops.model_call WHERE agent_run_id=old.id)
  OR (jsonb_array_length(old.route_plans)>0 AND EXISTS(
   SELECT FROM conv.tool_call WHERE agent_run_id=old.id AND tool_name NOT IN ('snapshot','request_scope')))) THEN
  RAISE EXCEPTION 'skill selection must precede execution' USING ERRCODE='22023';
 END IF;
 UPDATE conv.agent_run SET route_plans=plans,prompt_profile=p->>'prompt_profile',
  budget_profile=p->>'budget_profile',prompt_manifest_version=p->>'prompt_manifest_version'
  WHERE id=old.id RETURNING * INTO old;
 RETURN to_jsonb(old);
END $$;

CREATE OR REPLACE FUNCTION conv.finish_run(c jsonb,rid uuid,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old conv.agent_run; newrow conv.agent_run; boundary integer;
BEGIN
 PERFORM serve._context(c);
 PERFORM serve._keys(p,ARRAY['status','terminal_reason','route_plans','task_state_after','totals','trace_artifact_sha','final_message_id'],ARRAY['status']);
 IF p->>'status'='running' THEN RAISE EXCEPTION 'terminal status required' USING ERRCODE='22023'; END IF;
 SELECT * INTO old FROM conv.agent_run WHERE id=rid AND workspace_id=(c->>'workspace_id')::uuid
  AND conversation_id=(c->>'conversation_id')::uuid FOR UPDATE;
 IF old.id IS NULL THEN RAISE EXCEPTION 'run scope refused' USING ERRCODE='42501'; END IF;
 IF jsonb_array_length(old.route_plans) IN (1,2) AND old.route_plans->0 ? 'skill_id' THEN
  boundary:=CASE WHEN jsonb_array_length(old.route_plans)=2 THEN (old.route_plans->0->>'last_tool_seq')::integer END;
  p:=p||jsonb_build_object('route_plans',(SELECT jsonb_agg(entry||jsonb_build_object(
   'decision',CASE WHEN ordinal=jsonb_array_length(old.route_plans) AND p->>'status'='needs_input' THEN 'ask'
                   WHEN ordinal=jsonb_array_length(old.route_plans) AND p->>'status'='refused' THEN 'refuse'
                   ELSE entry->>'decision' END,
   'first_tool_seq',(SELECT min(seq) FROM conv.tool_call WHERE agent_run_id=rid AND
     (boundary IS NULL OR (ordinal=1 AND seq<=boundary) OR (ordinal=2 AND seq>boundary))),
   'last_tool_seq',(SELECT max(seq) FROM conv.tool_call WHERE agent_run_id=rid AND
     (boundary IS NULL OR (ordinal=1 AND seq<=boundary) OR (ordinal=2 AND seq>boundary)))) ORDER BY ordinal)
   FROM jsonb_array_elements(old.route_plans) WITH ORDINALITY AS e(entry,ordinal)));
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
