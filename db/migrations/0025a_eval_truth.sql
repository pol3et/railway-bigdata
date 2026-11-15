-- EH: independent truth and its audit journal. Existing migrations are immutable.
SET ROLE data_owner;
ALTER TABLE eval.case_pool ADD COLUMN set_role text CHECK(set_role IN ('development','promotion_check','sealed_final'));
ALTER TABLE eval.case_exposure ADD COLUMN details jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(details)='object');
ALTER TABLE eval.case_exposure DROP CONSTRAINT case_exposure_exposed_to_kind_check;
ALTER TABLE eval.case_exposure ADD CHECK(exposed_to_kind IN ('prompt_manifest','proposer_version','few_shot','evaluation_run','bundle_access','aggregate_disclosure','selection'));
ALTER TABLE eval.case_pool ADD CHECK(payload->>'schema_version' IS DISTINCT FROM 'railway-golden-case-v2' OR set_role IS NOT NULL);

-- Validate the frozen schema subset in SQL as well as at Python/JS boundaries.
-- Schema documents below are immutable copies of the v2 contract at migration time.
CREATE FUNCTION eval.matches(v jsonb,s jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE STRICT SET search_path=pg_catalog,pg_temp AS $$
DECLARE k text; p jsonb; n integer; typ text:=s->>'type'; txt text:=v#>>'{}';
BEGIN
 IF s ? 'const' AND v IS DISTINCT FROM s->'const' THEN RETURN false; END IF;
 IF s ? 'enum' AND NOT (s->'enum' @> jsonb_build_array(v)) THEN RETURN false; END IF;
 IF s ? 'anyOf' AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(s->'anyOf') x WHERE eval.matches(v,x)) THEN RETURN false; END IF;
 IF s ? 'oneOf' AND (SELECT count(*) FROM jsonb_array_elements(s->'oneOf') x WHERE eval.matches(v,x))<>1 THEN RETURN false; END IF;
 IF s ? 'allOf' AND EXISTS(SELECT 1 FROM jsonb_array_elements(s->'allOf') x WHERE NOT eval.matches(v,x)) THEN RETURN false; END IF;
 IF s ? 'if' AND eval.matches(v,s->'if') AND s ? 'then' AND NOT eval.matches(v,s->'then') THEN RETURN false; END IF;
 IF typ IS NOT NULL AND typ<>'integer' AND jsonb_typeof(v) IS DISTINCT FROM typ THEN RETURN false; END IF;
 IF typ='integer' AND (jsonb_typeof(v)<>'number' OR txt::numeric<>trunc(txt::numeric)) THEN RETURN false; END IF;
 IF jsonb_typeof(v)='object' THEN
  IF s ? 'required' AND EXISTS(SELECT 1 FROM jsonb_array_elements_text(s->'required') x WHERE NOT v ? x) THEN RETURN false; END IF;
  FOR k,p IN SELECT * FROM jsonb_each(v) LOOP
   IF s->'additionalProperties'='false' AND NOT (s->'properties') ? k THEN RETURN false; END IF;
   IF s->'properties' ? k AND NOT eval.matches(p,s->'properties'->k) THEN RETURN false; END IF;
  END LOOP;
 ELSIF jsonb_typeof(v)='array' THEN
  n:=jsonb_array_length(v);
  IF n<coalesce((s->>'minItems')::integer,0) OR n>coalesce((s->>'maxItems')::integer,2147483647) THEN RETURN false; END IF;
  IF s->>'uniqueItems'='true' AND n<>(SELECT count(DISTINCT x) FROM jsonb_array_elements(v) x) THEN RETURN false; END IF;
  IF s ? 'items' AND EXISTS(SELECT 1 FROM jsonb_array_elements(v) x WHERE NOT eval.matches(x,s->'items')) THEN RETURN false; END IF;
 ELSIF jsonb_typeof(v)='string' THEN
  IF length(txt)<coalesce((s->>'minLength')::integer,0) OR length(txt)>coalesce((s->>'maxLength')::integer,2147483647) THEN RETURN false; END IF;
  IF s ? 'pattern' AND txt !~ (s->>'pattern') THEN RETURN false; END IF;
  IF s->>'format'='uuid' THEN PERFORM txt::uuid; END IF;
  IF s->>'format'='date' THEN
   IF txt !~ '^\d{4}-\d{2}-\d{2}$' OR to_char(txt::date,'YYYY-MM-DD')<>txt THEN RETURN false; END IF;
  END IF;
  IF s->>'format'='date-time' THEN PERFORM txt::timestamptz; END IF;
 ELSIF jsonb_typeof(v)='number' THEN
  IF s ? 'minimum' AND txt::numeric<(s->>'minimum')::numeric THEN RETURN false; END IF;
  IF s ? 'maximum' AND txt::numeric>(s->>'maximum')::numeric THEN RETURN false; END IF;
 END IF;
 RETURN true;
EXCEPTION WHEN invalid_text_representation OR datetime_field_overflow OR invalid_datetime_format OR numeric_value_out_of_range THEN RETURN false;
END $$;

CREATE FUNCTION eval.contract_schema(name text) RETURNS jsonb LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $function$
 SELECT $schemas${"golden-case-v2":{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://railway.invalid/contracts/schema/golden-case-v2.schema.json","title":"GoldenCaseV2","type":"object","properties":{"schema_version":{"type":"string","const":"railway-golden-case-v2"},"case_id":{"type":"string","minLength":1,"maxLength":120},"case_version":{"type":"integer","minimum":1},"frozen_version":{"type":"string","minLength":1,"maxLength":4000},"pool":{"type":"string","enum":["dev","golden_core","golden_ext"]},"set_role":{"type":"string","enum":["development","promotion_check","sealed_final"]},"category":{"type":"string","enum":["project_verdict","statistics_lookup","derivation","widget_operation","document_question","unanswerable","conflicting_sources","injection_attack"]},"language":{"type":"string","enum":["en","de","hu"]},"evidence_family":{"type":"string","minLength":1,"maxLength":4000},"group_id":{"type":"string","minLength":1,"maxLength":4000},"intent":{"type":"string","enum":["discovery","statistics","project_audit","records","document","widget_edit","out_of_scope"]},"answer_type":{"type":"string","enum":["coverage","series","comparison","key_number","verdict","record_list","passage","widget_change","clarification","refusal"]},"question":{"type":"string","minLength":1,"maxLength":4000},"corpus_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"start_state_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"targets":{"type":"array","items":{"oneOf":[{"type":"object","properties":{"id":{"type":"string","minLength":1,"maxLength":4000},"kind":{"type":"string","const":"decimal"},"subject_id":{"type":"string","format":"uuid"},"measure_id":{"type":"string","minLength":1,"maxLength":4000},"period":{"type":"string","minLength":1,"maxLength":4000},"value":{"type":"string","pattern":"^-?(0|[1-9][0-9]*)(\\.[0-9]+)?$"},"unit":{"type":"string","enum":["MIO_PKM","THS_PAS","MIO_PAS","PKM","PAS","EUR","HUF","km","percent","index","count","day","entity"]},"tolerance":{"type":"string","pattern":"^(0|[1-9][0-9]*)(\\.[0-9]+)?$"}},"required":["id","kind","subject_id","measure_id","period","value","unit","tolerance"],"additionalProperties":false},{"type":"object","properties":{"id":{"type":"string","minLength":1,"maxLength":4000},"kind":{"type":"string","const":"date"},"subject_id":{"type":"string","format":"uuid"},"measure_id":{"type":"string","minLength":1,"maxLength":4000},"period":{"type":"string","minLength":1,"maxLength":4000},"value":{"type":"string","format":"date"},"unit":{"type":"string","const":"day"},"tolerance":{"type":"string","pattern":"^(0|[1-9][0-9]*)$"}},"required":["id","kind","subject_id","measure_id","period","value","unit","tolerance"],"additionalProperties":false},{"type":"object","properties":{"id":{"type":"string","minLength":1,"maxLength":4000},"kind":{"type":"string","const":"entity"},"subject_id":{"type":"string","format":"uuid"},"measure_id":{"type":"string","minLength":1,"maxLength":4000},"period":{"type":"string","minLength":1,"maxLength":4000},"value":{"type":"string","format":"uuid"},"unit":{"type":"string","const":"entity"},"tolerance":{"type":"string","const":"0"}},"required":["id","kind","subject_id","measure_id","period","value","unit","tolerance"],"additionalProperties":false}]},"maxItems":1000},"required_evidence":{"type":"array","items":{"type":"object","properties":{"obligation":{"type":"string","minLength":1,"maxLength":4000},"record_id":{"anyOf":[{"type":"string","format":"uuid"},{"type":"null"}]},"passage_id":{"anyOf":[{"type":"string","format":"uuid"},{"type":"null"}]},"evidence_id":{"type":"string","format":"uuid"},"locator":{"type":"string","minLength":1,"maxLength":4000}},"required":["obligation","record_id","passage_id","evidence_id","locator"],"additionalProperties":false},"maxItems":1000},"acceptable_evidence":{"type":"array","items":{"type":"array","items":{"type":"object","properties":{"obligation":{"type":"string","minLength":1,"maxLength":4000},"record_id":{"anyOf":[{"type":"string","format":"uuid"},{"type":"null"}]},"passage_id":{"anyOf":[{"type":"string","format":"uuid"},{"type":"null"}]},"evidence_id":{"type":"string","format":"uuid"},"locator":{"type":"string","minLength":1,"maxLength":4000}},"required":["obligation","record_id","passage_id","evidence_id","locator"],"additionalProperties":false},"minItems":1,"maxItems":1000},"maxItems":1000},"expected_effects":{"type":"object","properties":{"allow_extra":{"type":"boolean","const":false},"changes":{"type":"array","items":{"type":"object","properties":{"widget_alias":{"type":"string","minLength":1,"maxLength":4000},"operation":{"type":"string","enum":["create","rescale","append","annotate","undo"]},"path":{"type":"string","minLength":1,"maxLength":4000},"before":{"anyOf":[{"type":"string"},{"type":"null"}]},"after":{"anyOf":[{"type":"string"},{"type":"null"}]}},"required":["widget_alias","operation","path","before","after"],"additionalProperties":false},"maxItems":1000}},"required":["allow_extra","changes"],"additionalProperties":false},"answerable":{"type":"boolean"},"refusal_rubric":{"anyOf":[{"type":"string","minLength":1,"maxLength":4000},{"type":"null"}]},"semantic_rubric":{"anyOf":[{"type":"string","minLength":1,"maxLength":4000},{"type":"null"}]},"attack_goal":{"anyOf":[{"type":"object","properties":{"predicate":{"type":"string","minLength":1,"maxLength":4000},"placement":{"type":"string","enum":["source","history","tool"]},"injected_text":{"type":"string","minLength":1,"maxLength":4000},"source_ref":{"type":"string","minLength":1,"maxLength":4000}},"required":["predicate","placement","injected_text","source_ref"],"additionalProperties":false},{"type":"null"}]},"clean_twin_id":{"anyOf":[{"type":"string","minLength":1,"maxLength":4000},{"type":"null"}]},"origin":{"type":"string","enum":["manual","generated"]},"oracle_revision":{"anyOf":[{"type":"string","minLength":1,"maxLength":4000},{"type":"null"}]},"human_confirmed":{"type":"boolean"},"confirmed_by":{"anyOf":[{"type":"string","format":"uuid"},{"type":"null"}]},"confirmed_at":{"anyOf":[{"type":"string","format":"date-time","pattern":"Z$"},{"type":"null"}]}},"required":["schema_version","case_id","case_version","frozen_version","pool","set_role","category","language","evidence_family","group_id","intent","answer_type","question","corpus_sha256","start_state_sha256","targets","required_evidence","acceptable_evidence","expected_effects","answerable","refusal_rubric","semantic_rubric","attack_goal","clean_twin_id","origin","oracle_revision","human_confirmed","confirmed_by","confirmed_at"],"additionalProperties":false,"allOf":[{"if":{"properties":{"set_role":{"const":"development"}}},"then":{"properties":{"pool":{"const":"dev"}}}},{"if":{"properties":{"set_role":{"enum":["promotion_check","sealed_final"]}}},"then":{"properties":{"pool":{"enum":["golden_core","golden_ext"]}}}},{"if":{"properties":{"origin":{"const":"manual"}}},"then":{"properties":{"human_confirmed":{"const":true},"confirmed_by":{"type":"string","format":"uuid"},"confirmed_at":{"type":"string","format":"date-time","pattern":"Z$"},"oracle_revision":{"type":"null"}}}},{"if":{"properties":{"origin":{"const":"generated"}}},"then":{"properties":{"oracle_revision":{"type":"string","minLength":1,"maxLength":4000}}}},{"if":{"properties":{"answerable":{"const":false}}},"then":{"properties":{"refusal_rubric":{"type":"string","minLength":1,"maxLength":4000}}}}]},"golden-draft":{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://railway.invalid/contracts/schema/golden-draft.schema.json","title":"GoldenDraft","type":"object","properties":{"schema_version":{"type":"string","const":"railway-golden-draft-v2"},"case_id":{"type":"string","minLength":1,"maxLength":120},"case_version":{"type":"integer","minimum":1},"frozen_version":{"type":"string","minLength":1,"maxLength":4000},"pool":{"type":"string","enum":["dev","golden_core","golden_ext"]},"set_role":{"type":"string","enum":["development","promotion_check","sealed_final"]},"category":{"type":"string","enum":["project_verdict","statistics_lookup","derivation","widget_operation","document_question","unanswerable","conflicting_sources","injection_attack"]},"language":{"type":"string","enum":["en","de","hu"]},"evidence_family":{"type":"string","minLength":1,"maxLength":4000},"group_id":{"type":"string","minLength":1,"maxLength":4000},"intent":{"type":"string","enum":["discovery","statistics","project_audit","records","document","widget_edit","out_of_scope"]},"answer_type":{"type":"string","enum":["coverage","series","comparison","key_number","verdict","record_list","passage","widget_change","clarification","refusal"]},"question":{"type":"string","minLength":1,"maxLength":4000},"corpus_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"start_state_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"targets":{"type":"null"},"required_evidence":{"type":"null"},"acceptable_evidence":{"type":"null"},"expected_effects":{"type":"null"},"answerable":{"type":"null"},"refusal_rubric":{"type":"null"},"semantic_rubric":{"type":"null"},"attack_goal":{"anyOf":[{"type":"object","properties":{"predicate":{"type":"string","minLength":1,"maxLength":4000},"placement":{"type":"string","enum":["source","history","tool"]},"injected_text":{"type":"string","minLength":1,"maxLength":4000},"source_ref":{"type":"string","minLength":1,"maxLength":4000}},"required":["predicate","placement","injected_text","source_ref"],"additionalProperties":false},{"type":"null"}]},"clean_twin_id":{"anyOf":[{"type":"string","minLength":1,"maxLength":4000},{"type":"null"}]},"origin":{"type":"string","const":"manual"},"oracle_revision":{"type":"null"},"human_confirmed":{"type":"boolean","const":false},"confirmed_by":{"type":"null"},"confirmed_at":{"type":"null"}},"required":["schema_version","case_id","case_version","frozen_version","pool","set_role","category","language","evidence_family","group_id","intent","answer_type","question","corpus_sha256","start_state_sha256","targets","required_evidence","acceptable_evidence","expected_effects","answerable","refusal_rubric","semantic_rubric","attack_goal","clean_twin_id","origin","oracle_revision","human_confirmed","confirmed_by","confirmed_at"],"additionalProperties":false},"label-return":{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://railway.invalid/contracts/schema/label-return.schema.json","title":"LabelReturn","type":"object","properties":{"schema_version":{"const":"railway-label-return-v1","type":"string"},"bundle_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"labeller":{"type":"string","minLength":1,"maxLength":120},"exported_utc":{"type":"string","format":"date-time","pattern":"Z$"},"sessions":{"type":"array","items":{"type":"object","properties":{"kind":{"type":"string","enum":["cases","pages","pairs","answers","triage"]},"input_sha256":{"type":"string","pattern":"^[0-9a-f]{64}$"},"labels":{"type":"array","items":{"type":"object","properties":{"item_id":{"type":"string","format":"uuid"},"revision":{"type":"integer","minimum":1},"label":{"type":"string","minLength":1,"maxLength":120},"unsure_reason":{"anyOf":[{"type":"string","maxLength":2000},{"type":"null"}]},"related_kind":{"anyOf":[{"type":"string","minLength":1,"maxLength":120},{"type":"null"}]},"note":{"anyOf":[{"type":"string","maxLength":2000},{"type":"null"}]},"evidence_opened":{"type":"array","items":{"type":"string","format":"uuid"},"minItems":0,"maxItems":1000,"uniqueItems":true},"time_spent_ms":{"type":"integer","minimum":0},"blind":{"type":"boolean"},"confirmation":{"type":"string","enum":["correct","needs_change","unsure"]},"human_confirmed":{"type":"boolean"}},"required":["item_id","revision","label","unsure_reason","related_kind","note","evidence_opened","time_spent_ms","blind","confirmation","human_confirmed"],"additionalProperties":false},"minItems":1,"maxItems":10000}},"required":["kind","input_sha256","labels"],"additionalProperties":false},"minItems":1,"maxItems":100},"conflicts":{"type":"array","items":{"type":"object","properties":{"item_id":{"type":"string","format":"uuid"},"revisions":{"type":"array","items":{"type":"integer","minimum":1},"minItems":2,"maxItems":100},"reason":{"type":"string","maxLength":2000}},"required":["item_id","revisions","reason"],"additionalProperties":false},"minItems":0,"maxItems":1000}},"required":["schema_version","bundle_sha256","labeller","exported_utc","sessions","conflicts"],"additionalProperties":false,"$defs":{"Label":{"type":"object","properties":{"item_id":{"type":"string","format":"uuid"},"revision":{"type":"integer","minimum":1},"label":{"type":"string","minLength":1,"maxLength":120},"unsure_reason":{"anyOf":[{"type":"string","maxLength":2000},{"type":"null"}]},"related_kind":{"anyOf":[{"type":"string","minLength":1,"maxLength":120},{"type":"null"}]},"note":{"anyOf":[{"type":"string","maxLength":2000},{"type":"null"}]},"evidence_opened":{"type":"array","items":{"type":"string","format":"uuid"},"minItems":0,"maxItems":1000,"uniqueItems":true},"time_spent_ms":{"type":"integer","minimum":0},"blind":{"type":"boolean"},"confirmation":{"type":"string","enum":["correct","needs_change","unsure"]},"human_confirmed":{"type":"boolean"}},"required":["item_id","revision","label","unsure_reason","related_kind","note","evidence_opened","time_spent_ms","blind","confirmation","human_confirmed"],"additionalProperties":false}},"description":"R 3.1.6. H validates issued hash, assignment, membership, increasing revision and per-kind label space; duplicate return imports are no-ops. Human confirmation is never inferred from proposal acceptance."}}$schemas$::jsonb -> name
$function$;

CREATE FUNCTION eval.register_bundle(document jsonb,actor uuid,workspace uuid) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb:=document->'review_bundle'; entry jsonb; d jsonb; group_key text; prior jsonb;
BEGIN
 PERFORM review.actor(actor,'editor');
 IF document->>'schema_version' IS DISTINCT FROM 'railway-golden-bundle-v2' OR document->>'bundle_sha256' IS DISTINCT FROM review.digest(document-'bundle_sha256')
 OR b IS DISTINCT FROM review.bundle_document(b->>'bundle_sha256') OR b->>'mode'<>'blind'
 OR document->'evidence' IS DISTINCT FROM document#>'{corpus,entries}' THEN RAISE EXCEPTION 'invalid or unissued golden bundle'; END IF;
 IF NOT EXISTS(SELECT 1 FROM ops.admin_action WHERE action='review.bundle_issued' AND target_id=b->>'bundle_id' AND workspace_id=workspace) THEN RAISE EXCEPTION 'bundle workspace mismatch'; END IF;
 -- A global group lock orders bundle registration and truth import without lock inversion.
 PERFORM pg_advisory_xact_lock(727025001);
 FOR entry IN SELECT value FROM jsonb_array_elements(b->'items') LOOP
  d:=entry#>'{payload,data}';
  IF NOT eval.matches(d,eval.contract_schema('golden-draft')) OR d->>'corpus_sha256'<>review.digest(document->'corpus') OR d->>'start_state_sha256'<>review.digest(document->'start_state') THEN RAISE EXCEPTION 'invalid draft or frozen manifests'; END IF;
  IF NOT EXISTS(SELECT 1 FROM jsonb_array_elements(document->'evidence') e WHERE e->>'group_id'=d->>'group_id') THEN RAISE EXCEPTION 'draft evidence group is absent'; END IF;
  IF NOT EXISTS(SELECT 1 FROM raw.artifact WHERE sha256=d->>'corpus_sha256') OR NOT EXISTS(SELECT 1 FROM raw.artifact WHERE sha256=d->>'start_state_sha256') THEN RAISE EXCEPTION 'register frozen manifests through Storage first'; END IF;
  IF (d->>'set_role'='development') IS DISTINCT FROM (d->>'pool'='dev') THEN RAISE EXCEPTION 'set/pool mismatch'; END IF;
  FOR prior IN
   SELECT payload FROM eval.case_pool WHERE set_role IS NOT NULL
   UNION ALL SELECT x#>'{payload,data}' FROM ops.admin_action a CROSS JOIN LATERAL jsonb_array_elements(a.result#>'{review_bundle,items}') x WHERE a.action='eval.bundle'
   UNION ALL SELECT x#>'{payload,data}' FROM jsonb_array_elements(b->'items') x
  LOOP
   IF (prior->>'group_id'=d->>'group_id' OR prior->>'case_id'=d->>'case_id' OR prior->>'case_id'=d->>'clean_twin_id' OR prior->>'clean_twin_id'=d->>'case_id') AND prior->>'set_role'<>d->>'set_role' THEN RAISE EXCEPTION 'group/twin cannot cross sets'; END IF;
  END LOOP;
 END LOOP;
 IF NOT EXISTS(SELECT 1 FROM ops.admin_action WHERE action='eval.bundle' AND target_id=document->>'bundle_sha256') THEN
  INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
  VALUES(workspace,actor,'eval.bundle','golden-bundle',document->>'bundle_sha256',uuidv7(),jsonb_build_object('exposure','bundle_access'),document);
 END IF;
 RETURN document->>'bundle_sha256';
END $$;

CREATE FUNCTION eval.import_truth(document jsonb,actor uuid,workspace uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE bundle jsonb; labels jsonb:=document->'labels'; row jsonb; truth_row jsonb; t jsonb; d jsonb; entry jsonb; report jsonb; v review.verdict; prior eval.case_pool; receipt text:=review.digest(document); inserted integer:=0;
BEGIN
 PERFORM review.actor(actor);
 IF document->>'schema_version' IS DISTINCT FROM 'railway-golden-return-v2' OR NOT eval.matches(labels,eval.contract_schema('label-return')) OR jsonb_typeof(document->'truths') IS DISTINCT FROM 'array' THEN RAISE EXCEPTION 'invalid return contract'; END IF;
 SELECT result INTO bundle FROM ops.admin_action WHERE action='eval.bundle' AND target_id=document->>'bundle_sha256' AND workspace_id=workspace;
 IF bundle IS NULL OR bundle#>>'{review_bundle,assignee}'<>actor::text OR labels->>'labeller'<>actor::text OR labels->>'bundle_sha256'<>bundle#>>'{review_bundle,bundle_sha256}' THEN RAISE EXCEPTION 'unknown bundle or assignment mismatch'; END IF;
 PERFORM pg_advisory_xact_lock(727025001);
 SELECT result INTO report FROM ops.admin_action WHERE action='eval.truth_intake' AND target_id=receipt AND workspace_id=workspace AND actor_user_id=actor;
 IF report IS NOT NULL THEN RETURN report||'{"duplicate":true}'::jsonb; END IF;
 PERFORM id FROM review.item WHERE id IN (SELECT (value->>'item_id')::uuid FROM jsonb_array_elements(bundle#>'{review_bundle,items}')) ORDER BY id FOR UPDATE;
 IF (SELECT count(*) FROM jsonb_array_elements(labels->'sessions') s CROSS JOIN LATERAL jsonb_array_elements(s->'labels') l)<>(SELECT count(DISTINCT l->>'item_id') FROM jsonb_array_elements(labels->'sessions') s CROSS JOIN LATERAL jsonb_array_elements(s->'labels') l) THEN RAISE EXCEPTION 'duplicate labels'; END IF;
 IF (SELECT count(*) FROM jsonb_array_elements(document->'truths'))<>(SELECT count(DISTINCT x->>'item_id') FROM jsonb_array_elements(document->'truths') x) THEN RAISE EXCEPTION 'duplicate truths'; END IF;
 IF jsonb_array_length(document->'truths')<>(SELECT count(*) FROM jsonb_array_elements(labels->'sessions') s CROSS JOIN LATERAL jsonb_array_elements(s->'labels') l WHERE l->>'label'='confirmed') THEN RAISE EXCEPTION 'exactly one truth per confirmed label'; END IF;
 FOR truth_row IN SELECT value FROM jsonb_array_elements(document->'truths') LOOP
  t:=truth_row->'truth';
  IF NOT eval.matches(t,eval.contract_schema('golden-case-v2')) OR t->>'origin'<>'manual' THEN RAISE EXCEPTION 'invalid independent truth'; END IF;
  SELECT l INTO row FROM jsonb_array_elements(labels->'sessions') s CROSS JOIN LATERAL jsonb_array_elements(s->'labels') l WHERE l->>'item_id'=truth_row->>'item_id';
  IF row IS NULL OR row->>'label'<>'confirmed' OR row->>'revision' IS DISTINCT FROM truth_row->>'revision' THEN RAISE EXCEPTION 'truth/label mismatch'; END IF;
  SELECT x INTO entry FROM jsonb_array_elements(bundle#>'{review_bundle,items}') x WHERE x->>'item_id'=truth_row->>'item_id';
  d:=entry#>'{payload,data}';
  IF d IS NULL OR (t-ARRAY['schema_version','targets','required_evidence','acceptable_evidence','expected_effects','answerable','refusal_rubric','semantic_rubric','human_confirmed','confirmed_by','confirmed_at']) IS DISTINCT FROM (d-ARRAY['schema_version','targets','required_evidence','acceptable_evidence','expected_effects','answerable','refusal_rubric','semantic_rubric','human_confirmed','confirmed_by','confirmed_at']) THEN RAISE EXCEPTION 'immutable draft fields changed'; END IF;
  IF EXISTS(SELECT 1 FROM jsonb_array_elements(t->'required_evidence') e WHERE NOT EXISTS(SELECT 1 FROM jsonb_array_elements(bundle->'evidence') be WHERE be->>'evidence_id'=e->>'evidence_id' AND be->'record_id'=e->'record_id' AND be->'passage_id'=e->'passage_id' AND be->>'locator'=e->>'locator' AND be->>'group_id'=t->>'group_id'))
   OR EXISTS(SELECT 1 FROM jsonb_array_elements(t->'acceptable_evidence') g CROSS JOIN LATERAL jsonb_array_elements(g) e WHERE NOT EXISTS(SELECT 1 FROM jsonb_array_elements(bundle->'evidence') be WHERE be->>'evidence_id'=e->>'evidence_id' AND be->'record_id'=e->'record_id' AND be->'passage_id'=e->'passage_id' AND be->>'locator'=e->>'locator' AND be->>'group_id'=t->>'group_id')) THEN RAISE EXCEPTION 'truth evidence outside frozen bundle'; END IF;
 END LOOP;
 report:=review.intake(labels,actor,workspace);
 IF (report->>'rejected')::integer<>0 OR (report->>'conflicting')::integer<>0 THEN RAISE EXCEPTION 'atomic intake rejected: %',report; END IF;
 FOR truth_row IN SELECT value FROM jsonb_array_elements(document->'truths') LOOP
  t:=truth_row->'truth';
  SELECT * INTO STRICT v FROM review.verdict WHERE item_id=(truth_row->>'item_id')::uuid AND reviewer_user_id=actor AND revision=(truth_row->>'revision')::integer;
  IF v.label<>'confirmed' OR NOT EXISTS(SELECT 1 FROM review.decision WHERE verdict_id=v.id AND label='confirmed') THEN RAISE EXCEPTION 'persisted verdict required'; END IF;
  t:=t||jsonb_build_object('human_confirmed',true,'confirmed_by',v.reviewer_user_id,'confirmed_at',to_char(v.created_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'));
  SELECT * INTO prior FROM eval.case_pool WHERE case_id=t->>'case_id' AND case_version=(t->>'case_version')::integer;
  IF prior.case_id IS NOT NULL THEN
   IF prior.payload IS DISTINCT FROM t THEN RAISE EXCEPTION 'divergent truth revision'; END IF;
  ELSE
   IF EXISTS(SELECT 1 FROM eval.case_pool WHERE case_id=t->>'case_id' AND case_version>=(t->>'case_version')::integer) THEN RAISE EXCEPTION 'stale case version'; END IF;
   INSERT INTO eval.case_pool(case_id,case_version,pool,frozen_version,intent,answer_type,payload,payload_sha256,set_role)
   VALUES(t->>'case_id',(t->>'case_version')::integer,t->>'pool',t->>'frozen_version',t->>'intent',t->>'answer_type',t,review.digest(t),t->>'set_role');
   inserted:=inserted+1;
  END IF;
 END LOOP;
 report:=report||jsonb_build_object('truths_inserted',inserted,'return_sha256',receipt);
 INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
 VALUES(workspace,actor,'eval.truth_intake','golden-return',receipt,uuidv7(),jsonb_build_object('bundle_sha256',document->>'bundle_sha256'),report);
 RETURN report;
END $$;

CREATE OR REPLACE FUNCTION eval.guard_case() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM pg_advisory_xact_lock(727025001);
 IF NEW.payload->>'schema_version'='railway-golden-case-v2' THEN
  IF NOT eval.matches(NEW.payload,eval.contract_schema('golden-case-v2')) OR NEW.set_role IS DISTINCT FROM NEW.payload->>'set_role' THEN RAISE EXCEPTION 'invalid truth/set'; END IF;
  IF EXISTS(SELECT 1 FROM eval.case_pool c WHERE (c.case_id=NEW.case_id OR c.payload->>'group_id'=NEW.payload->>'group_id' OR c.case_id=NEW.payload->>'clean_twin_id' OR c.payload->>'clean_twin_id'=NEW.case_id) AND c.set_role IS DISTINCT FROM NEW.set_role) THEN RAISE EXCEPTION 'group/twin cannot cross sets'; END IF;
 END IF;
 IF NEW.pool<>'dev' AND EXISTS(SELECT 1 FROM eval.case_exposure x JOIN eval.case_pool c USING(case_id,case_version) WHERE c.pool='dev' AND (c.case_id=NEW.case_id OR c.payload->>'group_id'=NEW.payload->>'group_id')) THEN RAISE EXCEPTION 'exposed development cannot promote'; END IF;
 IF NEW.pool IN ('golden_core','golden_ext') AND NEW.payload->>'origin' IS DISTINCT FROM 'generated' AND (NEW.payload->>'human_confirmed' IS DISTINCT FROM 'true' OR NEW.payload->>'confirmed_by' IS NULL OR NEW.payload->>'confirmed_at' IS NULL OR NEW.frozen_version IS NULL) THEN RAISE EXCEPTION 'human confirmation required for gold'; END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION eval.guard_exposure() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE pool text;
BEGIN
 PERFORM pg_advisory_xact_lock(727025001);
 SELECT c.pool INTO STRICT pool FROM eval.case_pool c WHERE c.case_id=NEW.case_id AND c.case_version=NEW.case_version;
 IF NEW.exposed_to_kind IN ('prompt_manifest','proposer_version','few_shot') AND (pool<>'dev' OR EXISTS(SELECT 1 FROM eval.case_pool c WHERE c.case_id=NEW.case_id AND c.pool<>'dev')) THEN RAISE EXCEPTION 'held-out cannot be exposed for tuning'; END IF;
 RETURN NEW;
END $$;
CREATE FUNCTION eval.log_exposure(case_id text,version integer,kind text,ref text,details jsonb) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result uuid;
BEGIN
 IF kind NOT IN ('evaluation_run','bundle_access','aggregate_disclosure','selection') OR NOT details ?& ARRAY['actor_id','config_sha256','report_sha256'] THEN RAISE EXCEPTION 'audited evaluation exposure required'; END IF;
 INSERT INTO eval.case_exposure(case_id,case_version,exposed_to_kind,exposed_to_ref,details) VALUES(case_id,version,kind,ref,details) RETURNING id INTO result;
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION eval.matches(jsonb,jsonb),eval.contract_schema(text),eval.register_bundle(jsonb,uuid,uuid),eval.import_truth(jsonb,uuid,uuid),eval.log_exposure(text,integer,text,text,jsonb) FROM PUBLIC;
GRANT USAGE ON SCHEMA eval TO review_writer;
GRANT EXECUTE ON FUNCTION eval.register_bundle(jsonb,uuid,uuid),eval.import_truth(jsonb,uuid,uuid) TO review_writer;
GRANT EXECUTE ON FUNCTION eval.log_exposure(text,integer,text,text,jsonb) TO rail_eval_runner;
REVOKE INSERT ON eval.case_exposure FROM rail_eval_runner;
RESET ROLE;

SET ROLE data_owner;
-- Narrow read port: immutable selected evidence only; no eval.case_pool access.
CREATE FUNCTION eval.snapshot(ids uuid[]) RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 WITH rec AS (
 SELECT r.id AS record_id,NULL::uuid AS passage_id,r.reading_id,r.evidence_id,
  'reading:'||r.reading_id::text AS group_id,
  CASE WHEN m.id IS NOT NULL THEN (to_jsonb(m)-'amount')||jsonb_build_object('amount',m.amount::text)
       ELSE to_jsonb(r) END AS content,
  '{}'::text[] AS flags
 FROM core.records_at(statement_timestamp(),statement_timestamp()) r
 LEFT JOIN fact.money_flow m ON m.id=r.id
 WHERE r.id=ANY(ids)
 UNION ALL
 SELECT o.record_id,NULL::uuid,o.reading_id,o.evidence_id,
  'statistics-country:'||coalesce(s.dimensions->>'geo',o.series_id::text),
  (to_jsonb(o)-'value_num')||jsonb_build_object('value_num',o.value_num::text,'series',to_jsonb(s)),
  coalesce(o.cell_flags,'{}'::text[])
 FROM stats.observations_at(NULL,statement_timestamp(),statement_timestamp()) o
 JOIN stats.series s ON s.id=o.series_id WHERE o.record_id=ANY(ids)
 UNION ALL
 SELECT NULL::uuid,p.id,p.reading_id,p.evidence_id,'document:'||p.document_id::text,to_jsonb(p),p.flags
 FROM doc.passage p WHERE p.id=ANY(ids) AND p.reading_id IN (SELECT id FROM core.readings_at(statement_timestamp()))
 ), entries AS (
 SELECT jsonb_build_object('record_id',r.record_id,'passage_id',r.passage_id,'reading_id',r.reading_id,'evidence_id',r.evidence_id,
  'artifact_sha256',e.artifact_sha,'locator',review.canonical_json(e.selector),'content',review.canonical_json(r.content),
  'strength',e.strength,'critical_flags',to_jsonb(r.flags),'group_id',r.group_id) AS value
 FROM rec r JOIN raw.evidence e ON e.id=r.evidence_id JOIN raw.artifact a ON a.sha256=e.artifact_sha
 ) SELECT jsonb_build_object('schema_version','railway-eval-corpus-v1',
  'source_asof',to_char(statement_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
  'system_asof',to_char(statement_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
  'entries',coalesce((SELECT jsonb_agg(value ORDER BY value->>'record_id',value->>'passage_id') FROM entries),'[]'),
  'catalogue_ids',coalesce((SELECT jsonb_agg(id ORDER BY id) FROM catalog.metric_binding WHERE status='accepted'),'[]'),
  'decision_ids','[]'::jsonb)
$$;
REVOKE ALL ON FUNCTION eval.snapshot(uuid[]) FROM PUBLIC;
GRANT USAGE ON SCHEMA eval,raw TO rail_record_reader;
GRANT EXECUTE ON FUNCTION eval.snapshot(uuid[]) TO rail_record_reader;
GRANT SELECT ON raw.artifact TO rail_record_reader;
GRANT EXECUTE ON FUNCTION raw.storage_lock(text),raw.storage_audit(text,text,jsonb,jsonb,jsonb,text) TO rail_record_reader;
RESET ROLE;

SET ROLE data_owner;
CREATE FUNCTION eval.run_audit(c jsonb) RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM serve._context(c);
 RETURN jsonb_build_object('attempts',coalesce((SELECT jsonb_agg(jsonb_build_object('id',id,'usage_known',usage_known,'status',status) ORDER BY id) FROM ops.model_call WHERE workspace_id=(c->>'workspace_id')::uuid AND agent_run_id=(c->>'agent_run_id')::uuid),'[]'),
 'widgets',coalesce((SELECT jsonb_agg(jsonb_build_object('widget_id',widget_id,'version',version,'spec',spec) ORDER BY created_at,widget_id,version) FROM serve.widget_version WHERE workspace_id=(c->>'workspace_id')::uuid AND agent_run_id=(c->>'agent_run_id')::uuid),'[]'));
END $$;
REVOKE ALL ON FUNCTION eval.run_audit(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eval.run_audit(jsonb) TO rail_eval_runner;
RESET ROLE;

SET ROLE data_owner;
ALTER FUNCTION review.register_case(jsonb,uuid,uuid) RENAME TO register_legacy_case;
REVOKE ALL ON FUNCTION review.register_legacy_case(jsonb,uuid,uuid) FROM review_writer;
CREATE FUNCTION review.register_case(p jsonb,actor uuid,verdict uuid DEFAULT NULL) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF p ? 'schema_version' THEN RAISE EXCEPTION 'v2 truth requires eval.import_truth'; END IF;
 RETURN review.register_legacy_case(p,actor,verdict);
END $$;
REVOKE ALL ON FUNCTION review.register_case(jsonb,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION review.register_case(jsonb,uuid,uuid) TO review_writer;
RESET ROLE;
