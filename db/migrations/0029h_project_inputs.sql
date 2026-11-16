-- M4: registered project proposal inputs and selected project families.
-- Applied history is immutable; this migration is appended after 0029g.
SET ROLE view_owner;
GRANT CREATE ON SCHEMA agent_v TO data_owner;
SET ROLE data_owner;
CREATE OR REPLACE FUNCTION review.project_proposal_inputs(spec jsonb,config text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rel jsonb; rid uuid; status text; ids jsonb; ev uuid; parents jsonb; artifacts jsonb; source uuid;
BEGIN
 PERFORM core._require_writer(ARRAY['acq_writer']);
 IF jsonb_array_length(spec->'relations') NOT BETWEEN 1 AND 256 OR octet_length(spec::text)>1048576 THEN RAISE EXCEPTION 'project spec bound'; END IF;
 IF NOT EXISTS(SELECT FROM entity.entity e JOIN agent_v.records_at(statement_timestamp(),statement_timestamp()) r ON r.id=e.id WHERE e.id=(spec->>'project_id')::uuid AND e.entity_type='project') THEN RAISE EXCEPTION 'published project required'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('project-proposal:'||config,0));
 FOR rel IN SELECT * FROM jsonb_array_elements(spec->'relations') LOOP
  IF NOT EXISTS(SELECT FROM agent_v.records_at(statement_timestamp(),statement_timestamp()) WHERE id=(rel->>'subject_id')::uuid)
   OR NOT EXISTS(SELECT FROM agent_v.records_at(statement_timestamp(),statement_timestamp()) WHERE id=(rel->>'object_id')::uuid) THEN RAISE EXCEPTION 'published endpoints required'; END IF;
  IF rel->>'predicate'='about' AND NOT EXISTS(SELECT FROM fact.claim WHERE id=(rel->>'subject_id')::uuid) THEN RAISE EXCEPTION 'about subject must be a claim'; END IF;
  FOR ev IN SELECT value::uuid FROM jsonb_array_elements_text(rel->'evidence_ids') LOOP
   IF NOT EXISTS(SELECT FROM raw.evidence e JOIN core.record r ON r.evidence_id=e.id JOIN core.readings_at() rd ON rd.id=r.reading_id
    WHERE e.id=ev AND r.id IN ((rel->>'subject_id')::uuid,(rel->>'object_id')::uuid)) THEN RAISE EXCEPTION 'evidence must originate at a published endpoint'; END IF;
  END LOOP;
 END LOOP;
 SELECT r.id,r.status INTO rid,status FROM core.reading r WHERE r.processor_key='review.project_links@1' AND r.config_digest=config AND r.role='inference';
 SELECT coalesce(jsonb_agg(id ORDER BY id),'[]') INTO ids FROM core.record WHERE reading_id=rid AND kind='assertion';
 SELECT coalesce(jsonb_agg(DISTINCT rd.input_manifest_sha),'[]') INTO parents
 FROM jsonb_array_elements(spec->'relations') relation_inputs(value)
 JOIN core.record r ON r.id IN ((relation_inputs.value->>'subject_id')::uuid,(relation_inputs.value->>'object_id')::uuid)
 JOIN core.reading rd ON rd.id=r.reading_id;
 SELECT coalesce(jsonb_agg(DISTINCT e.artifact_sha),'[]') INTO artifacts
 FROM jsonb_array_elements(spec->'relations') relation_inputs(value),
 LATERAL jsonb_array_elements_text(relation_inputs.value->'evidence_ids') evs(value)
 JOIN raw.evidence e ON e.id=evs.value::uuid;
 SELECT ds.source_id INTO STRICT source FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id
 JOIN core.edition ed ON ed.id=rd.edition_id JOIN core.dataset ds ON ds.id=ed.dataset_id WHERE r.id=(spec->>'project_id')::uuid;
 RETURN jsonb_build_object('source_id',source,'parent_manifests',parents,'evidence_artifacts',artifacts,'published',coalesce(status='published',false),'assertion_ids',ids);
END $$;

CREATE FUNCTION doc.project_manifest_candidates(source_asof timestamptz,system_asof timestamptz,documents uuid[]) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 WITH gen AS MATERIALIZED (SELECT * FROM doc.selected_generations(source_asof,system_asof) WHERE document_id=ANY(documents)),
 members AS MATERIALIZED (SELECT * FROM doc.selected_members(source_asof,system_asof) WHERE document_id=ANY(documents)),
 tables AS MATERIALIZED (SELECT t.* FROM doc.doc_table t JOIN members m ON m.id=t.id AND m.family='tables'),
 passages AS MATERIALIZED (SELECT p.* FROM doc.passage p WHERE EXISTS(SELECT FROM members m WHERE m.id=p.id AND m.family='passages') OR EXISTS(SELECT FROM tables t WHERE t.passage_id=p.id)),
 chunks AS MATERIALIZED (SELECT c.* FROM doc.chunk c JOIN members m ON m.id=c.id AND m.family='chunks_embeddings'),
 pages AS MATERIALIZED (SELECT DISTINCT x FROM gen g,LATERAL jsonb_array_elements(g.body->'pages') x UNION SELECT jsonb_build_object('page_no',p.page_no,'reading_id',p.reading_id) FROM passages p WHERE p.page_no IS NOT NULL),
 readings AS (SELECT reading_id id FROM passages UNION SELECT reading_id FROM tables UNION SELECT reading_id FROM chunks
  UNION SELECT (x->>'reading_id')::uuid FROM pages
  UNION SELECT r.reading_id FROM core.record r JOIN members m ON m.id=r.id AND m.family='claims'),
 evidence AS (SELECT evidence_id id FROM passages UNION SELECT c.evidence_id FROM doc.table_cell c JOIN tables t ON t.id=c.table_id
  UNION SELECT p.evidence_id FROM doc.passage p JOIN tables t ON t.passage_id=p.id)
 SELECT jsonb_build_object('readings',(SELECT coalesce(jsonb_agg(id),'[]') FROM readings),
 'representations',jsonb_build_object(
 'document_manifests',(SELECT coalesce(jsonb_agg(jsonb_build_object('document_id',document_id,'sha',sha)),'[]') FROM doc.selected_manifests(source_asof,system_asof) WHERE document_id=ANY(documents)),
 'input_manifests',(SELECT coalesce(jsonb_agg(DISTINCT sha),'[]') FROM (
   SELECT body->>'input_manifest_sha' sha FROM gen UNION SELECT input_manifest_sha FROM core.reading r JOIN readings rd ON rd.id=r.id) q WHERE sha IS NOT NULL),
 'documents',(SELECT coalesce(jsonb_agg(document_id),'[]') FROM doc.selected_manifests(source_asof,system_asof) WHERE document_id=ANY(documents)),
 'passages',(SELECT coalesce(jsonb_agg(id),'[]') FROM passages),
 'pages',(SELECT coalesce(jsonb_agg(x),'[]') FROM pages),
 'tables',(SELECT coalesce(jsonb_agg(id),'[]') FROM tables),
 'cells',(SELECT coalesce(jsonb_agg(jsonb_build_object('table_id',c.table_id,'r',c.r,'c',c.c)),'[]') FROM doc.table_cell c JOIN tables t ON t.id=c.table_id),
 'chunks',(SELECT coalesce(jsonb_agg(id),'[]') FROM chunks),
 'chunk_passages',(SELECT coalesce(jsonb_agg(jsonb_build_object('chunk_id',cp.chunk_id,'passage_id',cp.passage_id)),'[]') FROM doc.chunk_passage cp JOIN chunks ch ON ch.id=cp.chunk_id),
 'embeddings',(SELECT coalesce(jsonb_agg(x),'[]') FROM gen g,LATERAL jsonb_array_elements(g.body->'embedding_keys') x WHERE g.family='chunks_embeddings'),
 'evidence',(SELECT coalesce(jsonb_agg(id),'[]') FROM evidence WHERE id IS NOT NULL)))
$$;
CREATE OR REPLACE FUNCTION agent_v.project_candidates(source_asof timestamptz,system_asof timestamptz,query text,limit_count integer) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 PERFORM serve._capability('rail_record_reader');
 IF limit_count NOT BETWEEN 1 AND 4 OR char_length(query) NOT BETWEEN 1 AND 240 THEN RAISE EXCEPTION 'project search bound'; END IF;
 SELECT coalesce(jsonb_agg(to_jsonb(x)),'[]') INTO result FROM (
 SELECT e.id project_id,min(n.name) name FROM entity.entity e JOIN agent_v.records_at(source_asof,system_asof) r ON r.id=e.id
 JOIN entity.entity_name n ON n.entity_id=e.id JOIN agent_v.records_at(source_asof,system_asof) nr ON nr.id=n.id
 WHERE e.entity_type='project' AND n.normalised_name=lower(btrim(query)) GROUP BY e.id ORDER BY e.id LIMIT limit_count
 ) x;
 RETURN result;
END $$;

CREATE OR REPLACE FUNCTION serve.register_project_manifest(c jsonb,project uuid) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE source_at timestamptz:=(c->>'source_asof')::timestamptz; system_at timestamptz:=(c->>'system_asof')::timestamptz;
 body jsonb; reps jsonb; caps jsonb; rds uuid[]; recs uuid[]; diagnostic uuid[]; accepted uuid[]; endpoints uuid[];
 claims uuid[]; passages uuid[]; decisions uuid[]; evidence uuid[]; docs uuid[]; prior serve.evidence_manifest; digest text; selected jsonb;
BEGIN
 PERFORM serve._capability('rail_record_reader'); PERFORM serve._capability('rail_document_reader'); PERFORM serve._capability('rail_result_writer');
 PERFORM serve._context(c); PERFORM conv.guard_run(c,NULL);
 IF source_at IS NULL OR system_at IS NULL OR c->>'task_id' IS NULL OR c->>'agent_run_id' IS NULL THEN RAISE EXCEPTION 'project task scope required'; END IF;
 PERFORM pg_advisory_xact_lock(hashtextextended('manifest:'||(c->>'workspace_id')||(c->>'conversation_id')||(c->>'task_id'),0));
 SELECT * INTO prior FROM serve.evidence_manifest WHERE workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid AND task_id=(c->>'task_id')::uuid;
 IF prior.sha IS NOT NULL THEN
  IF prior.agent_run_id<>(c->>'agent_run_id')::uuid OR prior.body#>'{representations,project_roots}' IS DISTINCT FROM jsonb_build_array(project)
    OR (prior.body->>'source_asof')::timestamptz IS DISTINCT FROM source_at OR (prior.body->>'system_asof')::timestamptz IS DISTINCT FROM system_at THEN RAISE EXCEPTION 'task manifest already frozen' USING ERRCODE='42501'; END IF;
  RETURN prior.sha;
 END IF;
 IF NOT EXISTS(SELECT FROM agent_v.records_at(source_at,system_at) r JOIN entity.entity e ON e.id=r.id WHERE e.id=project AND e.entity_type='project') THEN RAISE EXCEPTION 'published project unavailable'; END IF;
 -- LIMIT precedes aggregation. Inference assertions have published readings but no source occurrence.
 SELECT coalesce(array_agg(id),'{}') INTO diagnostic FROM (
 SELECT a.id FROM fact.assertion a JOIN core.record r ON r.id=a.id JOIN core.reading rd ON rd.id=r.reading_id
 WHERE (a.object_id=project AND a.predicate IN ('about','funds') OR a.predicate='has_contract' AND project IN (a.subject_id,a.object_id))
 AND rd.input_manifest_sha IS NOT NULL
 AND EXISTS(SELECT FROM agent_v.records_at(source_at,system_at) ep WHERE ep.id=a.subject_id)
 AND EXISTS(SELECT FROM agent_v.records_at(source_at,system_at) ep WHERE ep.id=a.object_id)
 AND rd.status='published' AND rd.published_at<=system_at AND r.state='present'
 AND ((rd.role='inference' AND rd.edition_id IS NULL AND r.known_from<=source_at) OR EXISTS(SELECT FROM agent_v.records_at(source_at,system_at) cr WHERE cr.id=r.id))
 ORDER BY a.id LIMIT 257) selected;
 IF cardinality(diagnostic)>256 THEN RAISE EXCEPTION 'project record bound exceeded' USING ERRCODE='54000'; END IF;
 SELECT coalesce(array_agg(d.id),'{}'),coalesce(array_agg(aid) FILTER(WHERE review.project_decision_accepted(d.id)),'{}') INTO decisions,accepted
 FROM unnest(diagnostic) aid JOIN LATERAL(SELECT dd.* FROM review.item i JOIN review.decision dd ON dd.item_id=i.id WHERE i.subject_record_id=aid AND dd.decided_at<=system_at ORDER BY dd.decided_at DESC,dd.id DESC LIMIT 1) d ON true;
 SELECT coalesce(array_agg(DISTINCT id),'{}') INTO endpoints FROM (
 SELECT subject_id id FROM fact.assertion WHERE id=ANY(accepted) UNION SELECT object_id FROM fact.assertion WHERE id=ANY(accepted)) e;
 IF EXISTS(SELECT id FROM unnest(endpoints) id EXCEPT SELECT id FROM agent_v.records_at(source_at,system_at)) THEN RAISE EXCEPTION 'accepted link endpoint closure unavailable'; END IF;
 SELECT coalesce(array_agg(cl.id),'{}'),coalesce(array_agg(cl.passage_id),'{}') INTO claims,passages FROM fact.claim cl WHERE cl.id=ANY(endpoints);
 -- Include only source rows reachable through accepted direct links; project attributes alone never admit money.
 SELECT coalesce(array_agg(id),'{}') INTO recs FROM (
 SELECT r.id FROM agent_v.records_at(source_at,system_at) r WHERE r.id=project OR r.id=ANY(endpoints)
 OR EXISTS(SELECT FROM entity.entity_name n WHERE n.id=r.id AND n.entity_id=project)
 OR EXISTS(SELECT FROM fact.claim cl WHERE cl.id=ANY(claims) AND cl.statement_id=r.id)
 OR EXISTS(SELECT FROM fact.money_flow m WHERE m.id=r.id AND m.context_id=ANY(array_remove(endpoints,project)))
 UNION SELECT unnest(accepted)
 LIMIT 257) selected;
 IF cardinality(recs)>256 OR cardinality(recs)+cardinality(diagnostic)-cardinality(accepted)>256 THEN RAISE EXCEPTION 'project record bound exceeded' USING ERRCODE='54000'; END IF;
 SELECT coalesce(array_agg(DISTINCT ev),'{}') INTO evidence FROM (
 SELECT evidence_id ev FROM core.record WHERE id=ANY(recs)
 UNION SELECT evidence_id FROM fact.assertion_evidence WHERE assertion_id=ANY(accepted)
 UNION SELECT evidence_id FROM doc.passage WHERE id=ANY(passages)) e;
 IF EXISTS(SELECT FROM fact.assertion a JOIN core.record r ON r.id=a.id JOIN core.reading rd ON rd.id=r.reading_id
 WHERE a.id=ANY(accepted) AND rd.role='inference' AND (NOT a.subject_id=ANY(recs) OR NOT a.object_id=ANY(recs)
 OR NOT EXISTS(SELECT FROM fact.assertion_evidence ae WHERE ae.assertion_id=a.id AND ae.evidence_id=ANY(evidence)))) THEN RAISE EXCEPTION 'inference evidence closure missing'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('record_id',r.id,'reading_id',r.reading_id,'fetch_id',oc.fetch_id)),'[]') INTO caps
 FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id
 JOIN LATERAL(SELECT o.fetch_id FROM core._occurrences(source_at,system_at) o WHERE o.edition_id=rd.edition_id ORDER BY o.source_time DESC,o.captured_at DESC,o.fetch_id DESC LIMIT 1) oc ON true
 WHERE r.id=ANY(recs);
 IF EXISTS(SELECT FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id WHERE r.id=ANY(recs) AND rd.role<>'inference'
 AND NOT EXISTS(SELECT FROM jsonb_array_elements(caps) cap WHERE cap->>'record_id'=r.id::text)) THEN RAISE EXCEPTION 'source occurrence closure missing'; END IF;
 SELECT coalesce(array_agg(DISTINCT document_id),'{}') INTO docs FROM doc.passage WHERE id=ANY(passages);
 SELECT doc.project_manifest_candidates(source_at,system_at,docs) INTO selected;
 SELECT coalesce(array_agg(DISTINCT rid),'{}') INTO rds FROM (
 SELECT reading_id rid FROM core.record WHERE id=ANY(recs) OR id=ANY(diagnostic)
 UNION SELECT jsonb_array_elements_text(selected->'readings')::uuid) rs;
 IF EXISTS(SELECT FROM unnest(passages) p WHERE NOT selected#>'{representations,passages}' @> jsonb_build_array(p)) THEN RAISE EXCEPTION 'passage generation unavailable'; END IF;
 reps:=jsonb_build_object('records',to_jsonb(recs),'evidence',to_jsonb(evidence),'documents',to_jsonb(docs),'passages',to_jsonb(passages),
 'pages',(SELECT coalesce(jsonb_agg(DISTINCT jsonb_build_object('reading_id',reading_id,'page_no',page_no)),'[]') FROM doc.passage WHERE id=ANY(passages) AND page_no IS NOT NULL),
 'tables','[]'::jsonb,'cells','[]'::jsonb,'chunks','[]'::jsonb,'chunk_passages','[]'::jsonb,'embeddings','[]'::jsonb,
 'project_roots',jsonb_build_array(project),'project_links',to_jsonb(diagnostic));
 -- Merge only selected families from documents reachable through accepted claims.
 -- The custom record/inference closure above remains authoritative for factual rows.
 reps:=serve._merge_manifest(jsonb_build_object('representations',reps),selected)->'representations';
 reps:=reps||jsonb_build_object('input_manifests',(
  SELECT coalesce(jsonb_agg(DISTINCT sha),'[]') FROM (
   SELECT input_manifest_sha sha FROM core.reading WHERE id=ANY(rds) AND input_manifest_sha IS NOT NULL
   UNION SELECT jsonb_array_elements_text(reps->'input_manifests')) pins));
 body:=serve._canonical_manifest(jsonb_build_object('version',2,'source_asof',c->'source_asof','system_asof',c->'system_asof','catalogue','{}'::jsonb,
 'readings',to_jsonb(rds),'captures',caps,'decisions',to_jsonb(decisions),'representations',reps,'selected_results','[]'::jsonb));
 IF serve._manifest_entries(body)>100000 OR octet_length(body::text)
 + (SELECT coalesce(sum(octet_length(to_jsonb(r)::text)+octet_length(coalesce(to_jsonb(cl)::text,''))+octet_length(coalesce(to_jsonb(m)::text,''))+octet_length(coalesce(to_jsonb(n)::text,''))+octet_length(coalesce(to_jsonb(st)::text,''))),0) FROM core.record r LEFT JOIN fact.claim cl ON cl.id=r.id LEFT JOIN fact.money_flow m ON m.id=r.id LEFT JOIN entity.entity_name n ON n.id=r.id LEFT JOIN fact.statement st ON st.id=r.id WHERE r.id=ANY(recs))
 + (SELECT coalesce(sum(octet_length(text)),0) FROM doc.passage p WHERE reps->'passages' @> jsonb_build_array(p.id))>8388608 THEN RAISE EXCEPTION 'project byte bound exceeded' USING ERRCODE='54000'; END IF;
 digest:=serve._digest(body);
 INSERT INTO serve.evidence_manifest VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,(c->>'task_id')::uuid,(c->>'agent_run_id')::uuid,digest,body);
 RETURN digest;
END $$;

REVOKE ALL ON FUNCTION doc.project_manifest_candidates(timestamptz,timestamptz,uuid[]) FROM PUBLIC;
RESET ROLE;
SET ROLE view_owner;
REVOKE CREATE ON SCHEMA agent_v FROM data_owner;
RESET ROLE;
