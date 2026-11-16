-- AR: manual project links through the existing blind bundle/intake.
SET ROLE data_owner;
CREATE OR REPLACE FUNCTION review.put_item(p jsonb, actor uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result uuid; k review.item_kind; a fact.assertion; data jsonb; digest text;
BEGIN
 PERFORM review.actor(actor,'editor');
 SELECT * INTO STRICT k FROM review.item_kind WHERE key=p->>'kind';
 IF k.key NOT IN ('match.contract_implements_project','match.funding_funds_project','match.passage_about_project','judge.claim_support','judge.refusal','judge.verdict','parse.page_gold','label.case') THEN RAISE EXCEPTION 'deferred item kind'; END IF;
 data:=p->'payload'; digest:=review.digest(data);
 IF data->>'kind' IS DISTINCT FROM (CASE WHEN k.key LIKE 'match.%' THEN 'pairs' WHEN k.key LIKE 'judge.%' THEN 'answers' WHEN k.key='label.case' THEN 'cases' WHEN k.key='parse.page_gold' THEN 'pages' END) THEN RAISE EXCEPTION 'review.item_invalid: payload kind mismatch'; END IF;
 IF data IS NULL OR jsonb_typeof(data)<>'object' OR NOT data ?& ARRAY['kind','data'] OR p->>'payload_sha256' IS DISTINCT FROM digest THEN
  RAISE EXCEPTION 'review.item_invalid: payload/hash' USING ERRCODE='23514';
 END IF;
 IF k.apply_action='write_assertion' THEN
  SELECT * INTO a FROM fact.assertion WHERE id=(p->>'subject_record_id')::uuid;
  IF a.id IS NULL OR data->>'kind'<>'pairs' OR a.subject_id::text IS DISTINCT FROM data#>>'{data,subject_id}' OR a.object_id::text IS DISTINCT FROM data#>>'{data,object_id}' OR a.predicate IS DISTINCT FROM data#>>'{data,predicate}'
    OR (k.key='match.contract_implements_project' AND a.predicate<>'has_contract') OR (k.key='match.funding_funds_project' AND a.predicate<>'funds') OR (k.key='match.passage_about_project' AND a.predicate<>'about') THEN
   RAISE EXCEPTION 'review.item_invalid: assertion mismatch' USING ERRCODE='23514';
  END IF;
 END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended(coalesce(p->>'subject_record_id','')||digest||coalesce(p->>'origin','owner')||coalesce(p->>'workspace_id',''),0));
 SELECT id INTO result FROM review.item WHERE kind=k.key AND payload_sha256=digest AND subject_record_id IS NOT DISTINCT FROM (p->>'subject_record_id')::uuid AND workspace_id IS NOT DISTINCT FROM (p->>'workspace_id')::uuid AND origin=coalesce(p->>'origin','owner') AND supersedes_item_id IS NULL;
 IF result IS NOT NULL THEN RETURN result; END IF;
 INSERT INTO review.item(kind,subject_record_id,subject_refs,workspace_id,payload,payload_sha256,origin,priority,group_key)
 VALUES(k.key,(p->>'subject_record_id')::uuid,coalesce(p->'subject_refs','{}'),(p->>'workspace_id')::uuid,data,digest,coalesce(p->>'origin','owner'),coalesce((p->>'priority')::integer,0),p->>'group_key') RETURNING id INTO result;
 RETURN result;
END $$;

CREATE OR REPLACE FUNCTION review.request_review(assertion_id uuid, actor uuid, workspace uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE a fact.assertion; kind text; evidence jsonb;
BEGIN
 PERFORM review.actor(actor);
 SELECT * INTO STRICT a FROM fact.assertion WHERE id=assertion_id;
 kind:=CASE a.predicate WHEN 'about' THEN 'match.passage_about_project' WHEN 'funds' THEN 'match.funding_funds_project' WHEN 'has_contract' THEN 'match.contract_implements_project' END;
 IF kind IS NULL THEN RAISE EXCEPTION 'unsupported demand link'; END IF;
 -- Demand is allowed for the trusted agent role and never changes link status.
 SELECT coalesce(jsonb_agg(evidence_id::text),'[]') INTO evidence FROM fact.assertion_evidence WHERE fact.assertion_evidence.assertion_id=a.id;
 PERFORM pg_advisory_xact_lock(hashtextextended(assertion_id::text||workspace::text,1));
 IF EXISTS(SELECT 1 FROM review.item WHERE subject_record_id=a.id AND origin='demand' AND workspace_id=workspace) THEN
  RETURN (SELECT id FROM review.item WHERE subject_record_id=a.id AND origin='demand' AND workspace_id=workspace ORDER BY created_at LIMIT 1);
 END IF;
 DECLARE payload jsonb; result uuid; BEGIN
 payload:=jsonb_build_object('kind','pairs','data',jsonb_build_object('subject_id',a.subject_id,'object_id',a.object_id,'predicate',a.predicate,'subject_label',a.subject_id::text,'object_label',a.object_id::text,'evidence_ids',evidence));
 INSERT INTO review.item(kind,subject_record_id,workspace_id,payload,payload_sha256,origin,priority,subject_refs)
 VALUES(kind,a.id,workspace,payload,review.digest(payload),'demand',100,'{"signal":"data.link_unreviewed","priority":"verdict_blocking"}') RETURNING id INTO result;
 RETURN result; END;
END $$;


-- Positive labels are kind-specific and require an exact confirmed human verdict.
CREATE FUNCTION review.project_decision_accepted(decision uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT EXISTS(SELECT FROM review.decision d JOIN review.item i ON i.id=d.item_id
 JOIN review.verdict v ON v.id=d.verdict_id AND v.item_id=i.id
 JOIN fact.assertion a ON a.id=i.subject_record_id
 WHERE d.id=decision AND d.basis IN ('human','adjudicated','reversal')
 AND v.label=d.label AND v.sub_labels->>'human_confirmed'='true'
 AND v.sub_labels->>'payload_sha256'=i.payload_sha256
 AND (CASE i.kind WHEN 'match.passage_about_project' THEN a.predicate='about' AND d.label='about'
 WHEN 'match.funding_funds_project' THEN a.predicate='funds' AND d.label='yes'
 WHEN 'match.contract_implements_project' THEN a.predicate='has_contract' AND d.label='yes' ELSE false END))
$$;

INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref)
VALUES('review.project_links@1','acq_writer','cpu','review','admin',1,'{}',60,10,'project:{digest}','{}','{}','none',1,'none','{}','railway_engine.review.project.service:publish_candidates','db/tests/AR');

CREATE FUNCTION review.project_proposal_inputs(spec jsonb,config text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rel jsonb; rid uuid; status text; ids jsonb; ev uuid;
BEGIN
 PERFORM core._require_writer(ARRAY['acq_writer']);
 IF jsonb_array_length(spec->'relations') NOT BETWEEN 1 AND 256 OR octet_length(spec::text)>1048576 THEN RAISE EXCEPTION 'project spec bound'; END IF;
 IF NOT EXISTS(SELECT FROM entity.entity e JOIN core.records_at() r ON r.id=e.id WHERE e.id=(spec->>'project_id')::uuid AND e.entity_type='project') THEN RAISE EXCEPTION 'published project required'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('project-proposal:'||config,0));
 FOR rel IN SELECT * FROM jsonb_array_elements(spec->'relations') LOOP
  IF NOT EXISTS(SELECT FROM core.records_at() WHERE id=(rel->>'subject_id')::uuid)
   OR NOT EXISTS(SELECT FROM core.records_at() WHERE id=(rel->>'object_id')::uuid) THEN RAISE EXCEPTION 'published endpoints required'; END IF;
  IF rel->>'predicate'='about' AND NOT EXISTS(SELECT FROM fact.claim WHERE id=(rel->>'subject_id')::uuid) THEN RAISE EXCEPTION 'about subject must be a claim'; END IF;
  FOR ev IN SELECT value::uuid FROM jsonb_array_elements_text(rel->'evidence_ids') LOOP
   IF NOT EXISTS(SELECT FROM raw.evidence e JOIN core.record r ON r.evidence_id=e.id JOIN core.readings_at() rd ON rd.id=r.reading_id
    WHERE e.id=ev AND r.id IN ((rel->>'subject_id')::uuid,(rel->>'object_id')::uuid)) THEN RAISE EXCEPTION 'evidence must originate at a published endpoint'; END IF;
  END LOOP;
 END LOOP;
 SELECT r.id,r.status INTO rid,status FROM core.reading r WHERE r.processor_key='review.project_links@1' AND r.config_digest=config AND r.role='inference';
 SELECT coalesce(jsonb_agg(id ORDER BY id),'[]') INTO ids FROM core.record WHERE reading_id=rid AND kind='assertion';
 RETURN jsonb_build_object('published',coalesce(status='published',false),'assertion_ids',ids);
END $$;

CREATE FUNCTION review.project_accepted_bundle(bundle_hash text,actor uuid,workspace uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 PERFORM review.actor(actor);
 IF NOT EXISTS(SELECT FROM ops.admin_action aa WHERE action='review.bundle_issued' AND aa.result->>'bundle_sha256'=bundle_hash AND workspace_id=workspace
 AND (actor_user_id=actor OR aa.result->>'assignee'=actor::text)) THEN RAISE EXCEPTION 'bundle outside actor workspace' USING ERRCODE='42501'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('assertion_id',a.id,'subject_id',a.subject_id,'predicate',a.predicate,'object_id',a.object_id,'decision_id',d.id,'basis',d.basis) ORDER BY a.id),'[]') INTO result
 FROM review.bundle b CROSS JOIN LATERAL unnest(b.item_ids) item_id
 JOIN review.item i ON i.id=item_id JOIN fact.assertion a ON a.id=i.subject_record_id
 JOIN LATERAL(SELECT dd.* FROM review.decision dd WHERE dd.item_id=i.id ORDER BY decided_at DESC,id DESC LIMIT 1) d ON true
 WHERE b.sha256=bundle_hash AND review.project_decision_accepted(d.id);
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION review.project_decision_accepted(uuid),review.project_proposal_inputs(jsonb,text),review.project_accepted_bundle(text,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION review.project_proposal_inputs(jsonb,text) TO acq_writer;
GRANT EXECUTE ON FUNCTION review.project_accepted_bundle(text,uuid,uuid) TO review_writer;
GRANT USAGE ON SCHEMA review TO acq_writer;
RESET ROLE;
