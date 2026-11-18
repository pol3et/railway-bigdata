-- A3: routing records the model's primary and second choice before execution.
-- No new table; the run lock serializes append-only selection and termination.
SET LOCAL ROLE view_owner;
GRANT USAGE,CREATE ON SCHEMA agent_v TO data_owner;
SET LOCAL ROLE data_owner;

ALTER TABLE conv.agent_run DROP CONSTRAINT agent_run_prompt_profile_check;
ALTER TABLE conv.agent_run ADD CONSTRAINT agent_run_prompt_profile_check
 CHECK (prompt_profile IN ('evidence','edit','planning'));

CREATE FUNCTION agent_v.routing_availability(c jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM serve._capability('rail_catalog_reader');
 PERFORM serve._context(c);
 IF c->>'source_asof' IS NULL OR c->>'system_asof' IS NULL THEN
  RAISE EXCEPTION 'routing clocks required' USING ERRCODE='22023';
 END IF;
 RETURN jsonb_build_object(
  'statistics',EXISTS(SELECT FROM stats.series s WHERE s.created_at<=(c->>'system_asof')::timestamptz
    AND EXISTS(SELECT FROM serve._statistics_memberships(ARRAY[s.id],
      (c->>'source_asof')::timestamptz,(c->>'system_asof')::timestamptz) m WHERE m.state='present')),
  'documents',EXISTS(SELECT FROM doc.document d WHERE serve._manifest_document(d.id,
    (c->>'source_asof')::timestamptz,(c->>'system_asof')::timestamptz) IS NOT NULL));
END $$;
REVOKE ALL ON FUNCTION agent_v.routing_availability(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.routing_availability(jsonb) TO rail_catalog_reader;

CREATE OR REPLACE FUNCTION conv.record_skill_selection(c jsonb,p jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE old conv.agent_run; selection jsonb; plans jsonb; primary_route conv.tool_call;
        switch_receipt conv.tool_call; chain integer; expected jsonb; model_selected boolean;
BEGIN
 PERFORM serve._context(c);
 PERFORM serve._keys(p,ARRAY['selection','prompt_profile','budget_profile','prompt_manifest_version'],
  ARRAY['selection','prompt_profile','budget_profile','prompt_manifest_version']);
 selection:=p->'selection';
 PERFORM serve._keys(selection,ARRAY['skill_id','skill_version','skill_digest','registry_digest','selected_by','rule',
  'shortlist','rule_margin','classifier_used','ambiguity','decision','chain_index','first_tool_seq','last_tool_seq'],
  ARRAY['skill_id','skill_version','skill_digest','registry_digest','selected_by','rule','shortlist',
  'classifier_used','decision','chain_index']);
 model_selected:=selection->>'selected_by'='model';
 IF NOT coalesce((selection->>'skill_id')~'^[a-z][a-z0-9-]{0,63}$',false)
 OR NOT coalesce((selection->>'skill_version')~'^[0-9]+[.][0-9]+$',false)
 OR NOT coalesce((selection->>'skill_digest')~'^[0-9a-f]{64}$',false)
 OR NOT coalesce((selection->>'registry_digest')~'^[0-9a-f]{64}$',false)
 OR selection->>'registry_digest' IS DISTINCT FROM p->>'prompt_manifest_version'
 OR NOT coalesce(selection->>'selected_by' IN ('direct','pending','rule','model'),false)
 OR NOT coalesce(selection->>'decision' IN ('proceed','refuse'),false)
 OR selection->'classifier_used' IS DISTINCT FROM to_jsonb(model_selected)
 OR NOT coalesce(selection->'chain_index' IN ('0'::jsonb,'1'::jsonb),false)
 OR jsonb_typeof(selection->'shortlist') IS DISTINCT FROM 'array'
 OR selection->'rule_margin' IS DISTINCT FROM 'null'::jsonb
 OR selection->'ambiguity' IS DISTINCT FROM 'null'::jsonb
 OR selection->'first_tool_seq' IS DISTINCT FROM 'null'::jsonb
 OR selection->'last_tool_seq' IS DISTINCT FROM 'null'::jsonb
 OR NOT coalesce(p->>'prompt_profile' IN ('evidence','edit','planning'),false)
 OR p->>'budget_profile' IS DISTINCT FROM 'standard' THEN
  RAISE EXCEPTION 'invalid skill selection' USING ERRCODE='22023';
 END IF;
 chain:=(selection->>'chain_index')::integer;
 SELECT * INTO old FROM conv.agent_run WHERE id=(c->>'agent_run_id')::uuid
  AND workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid
  AND task_id=(c->>'task_id')::uuid FOR UPDATE;
 IF old.id IS NULL THEN RAISE EXCEPTION 'skill run scope refused' USING ERRCODE='42501'; END IF;
 IF old.status<>'running' THEN RAISE EXCEPTION 'skill run has ended' USING ERRCODE='55000'; END IF;
 -- Retrying either recorded chain entry never replaces another entry.
 IF old.route_plans->chain=selection AND old.budget_profile=p->>'budget_profile'
 AND old.prompt_manifest_version=p->>'prompt_manifest_version'
 AND (chain=1 OR old.prompt_profile=p->>'prompt_profile') THEN
  RETURN to_jsonb(old);
 END IF;
 IF model_selected THEN
  SELECT * INTO primary_route FROM conv.tool_call WHERE agent_run_id=old.id
   AND workspace_id=old.workspace_id AND tool_name='route_decision' AND allowed AND status='ok'
   ORDER BY seq LIMIT 1;
  IF primary_route.id IS NULL OR (SELECT count(*) FROM conv.tool_call
    WHERE agent_run_id=old.id AND tool_name='route_decision')<>1 THEN
   RAISE EXCEPTION 'one recorded route decision is required' USING ERRCODE='22023';
  END IF;
  expected:=jsonb_build_array(primary_route.args->'skill_id');
  IF primary_route.args->>'second_choice' IS NOT NULL THEN
   IF primary_route.args->>'second_choice'=primary_route.args->>'skill_id' THEN
    RAISE EXCEPTION 'duplicate route candidate' USING ERRCODE='22023';
   END IF;
   expected:=expected||jsonb_build_array(primary_route.args->'second_choice');
  END IF;
  IF selection->'shortlist' IS DISTINCT FROM expected
   OR selection->>'skill_id' IS DISTINCT FROM expected->>chain
   OR selection->>'rule' IS DISTINCT FROM (CASE WHEN chain=0 THEN 'route_decision' ELSE 'wrong_skill' END) THEN
   RAISE EXCEPTION 'selection differs from recorded route' USING ERRCODE='22023';
  END IF;
  IF chain=0 THEN
   IF jsonb_array_length(old.route_plans)<>0 OR EXISTS(SELECT FROM conv.tool_call WHERE agent_run_id=old.id
      AND tool_name NOT IN ('route_decision','catalogue_search','catalogue_coverage','snapshot','request_scope')) THEN
    RAISE EXCEPTION 'model selection must precede execution' USING ERRCODE='22023';
   END IF;
   plans:=jsonb_build_array(selection);
  ELSE
   IF jsonb_array_length(old.route_plans)<>1 OR old.route_plans->0->>'selected_by'<>'model'
    OR old.route_plans->0->'shortlist' IS DISTINCT FROM expected
    OR old.route_plans->0->>'skill_id' IS DISTINCT FROM expected->>0
    OR old.prompt_manifest_version IS DISTINCT FROM p->>'prompt_manifest_version' THEN
    RAISE EXCEPTION 'only the recorded second choice may follow' USING ERRCODE='22023';
   END IF;
   SELECT * INTO switch_receipt FROM conv.tool_call WHERE agent_run_id=old.id AND workspace_id=old.workspace_id
    AND tool_name='wrong_skill' AND allowed AND status='ok'
    AND args=jsonb_build_object('skill_id',expected->>1) AND seq>primary_route.seq ORDER BY seq LIMIT 1;
   IF switch_receipt.id IS NULL
    OR (SELECT count(*) FROM conv.tool_call WHERE agent_run_id=old.id AND tool_name='wrong_skill')<>1
    OR switch_receipt.seq<>(SELECT max(seq) FROM conv.tool_call WHERE agent_run_id=old.id)
    OR EXISTS(SELECT FROM conv.tool_call WHERE agent_run_id=old.id
       AND tool_name NOT IN ('route_decision','catalogue_search','catalogue_coverage','wrong_skill','snapshot','request_scope')) THEN
    RAISE EXCEPTION 'a pre-execution wrong_skill receipt is required' USING ERRCODE='22023';
   END IF;
   plans:=old.route_plans||jsonb_build_array(selection);
  END IF;
 ELSE
  IF chain<>0 OR selection->'shortlist'<>'[]'::jsonb THEN
   RAISE EXCEPTION 'typed selections do not switch' USING ERRCODE='22023';
  END IF;
  -- Historical lookup refinement remains readable/retryable; no text routes here.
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
   OR (jsonb_array_length(old.route_plans)>0 AND EXISTS(SELECT FROM conv.tool_call WHERE agent_run_id=old.id
       AND tool_name NOT IN ('snapshot','request_scope'))) THEN
   RAISE EXCEPTION 'typed selection must precede execution' USING ERRCODE='22023';
  END IF;
  plans:=jsonb_build_array(selection);
 END IF;
 UPDATE conv.agent_run SET route_plans=plans,
  prompt_profile=CASE WHEN chain=0 THEN p->>'prompt_profile' ELSE old.prompt_profile END,
  budget_profile=p->>'budget_profile',prompt_manifest_version=p->>'prompt_manifest_version'
  WHERE id=old.id RETURNING * INTO old;
 RETURN to_jsonb(old);
END $$;
REVOKE ALL ON FUNCTION conv.record_skill_selection(jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION conv.record_skill_selection(jsonb,jsonb) TO rail_agent_writer;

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
  IF jsonb_array_length(old.route_plans)=2 THEN
   SELECT min(seq) INTO boundary FROM conv.tool_call WHERE agent_run_id=rid AND tool_name='wrong_skill' AND allowed AND status='ok';
  END IF;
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
SET LOCAL ROLE view_owner;
REVOKE CREATE ON SCHEMA agent_v FROM data_owner;
RESET ROLE;
