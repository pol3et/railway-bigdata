-- AR: bounded project closure. Diagnostic link IDs carry no factual values.
SET ROLE view_owner;
GRANT CREATE ON SCHEMA agent_v TO data_owner;
SET ROLE data_owner;

CREATE FUNCTION agent_v.project_candidates(source_asof timestamptz,system_asof timestamptz,query text,limit_count integer) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 PERFORM serve._capability('rail_record_reader');
 IF limit_count NOT BETWEEN 1 AND 4 OR char_length(query) NOT BETWEEN 1 AND 240 THEN RAISE EXCEPTION 'project search bound'; END IF;
 SELECT coalesce(jsonb_agg(to_jsonb(x)),'[]') INTO result FROM (
 SELECT e.id project_id,min(n.name) name FROM entity.entity e JOIN core.records_at(source_asof,system_asof) r ON r.id=e.id
 JOIN entity.entity_name n ON n.entity_id=e.id JOIN core.records_at(source_asof,system_asof) nr ON nr.id=n.id
 WHERE e.entity_type='project' AND n.normalised_name=lower(btrim(query)) GROUP BY e.id ORDER BY e.id LIMIT limit_count
 ) x;
 RETURN result;
END $$;

CREATE FUNCTION serve.register_project_manifest(c jsonb,project uuid) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE source_at timestamptz:=(c->>'source_asof')::timestamptz; system_at timestamptz:=(c->>'system_asof')::timestamptz;
 body jsonb; reps jsonb; caps jsonb; rds uuid[]; recs uuid[]; diagnostic uuid[]; accepted uuid[]; endpoints uuid[];
 claims uuid[]; passages uuid[]; decisions uuid[]; evidence uuid[]; docs uuid[]; prior serve.evidence_manifest; digest text;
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
 IF NOT EXISTS(SELECT FROM core.records_at(source_at,system_at) r JOIN entity.entity e ON e.id=r.id WHERE e.id=project AND e.entity_type='project') THEN RAISE EXCEPTION 'published project unavailable'; END IF;
 -- LIMIT precedes aggregation. Inference assertions have published readings but no source occurrence.
 SELECT coalesce(array_agg(id),'{}') INTO diagnostic FROM (
 SELECT a.id FROM fact.assertion a JOIN core.record r ON r.id=a.id JOIN core.reading rd ON rd.id=r.reading_id
 WHERE (a.object_id=project AND a.predicate IN ('about','funds') OR a.predicate='has_contract' AND project IN (a.subject_id,a.object_id))
 AND rd.status='published' AND rd.published_at<=system_at AND r.state='present'
 AND ((rd.role='inference' AND rd.edition_id IS NULL AND r.known_from<=source_at) OR EXISTS(SELECT FROM core.records_at(source_at,system_at) cr WHERE cr.id=r.id))
 ORDER BY a.id LIMIT 257) selected;
 IF cardinality(diagnostic)>256 THEN RAISE EXCEPTION 'project record bound exceeded' USING ERRCODE='54000'; END IF;
 SELECT coalesce(array_agg(d.id),'{}'),coalesce(array_agg(aid) FILTER(WHERE review.project_decision_accepted(d.id)),'{}') INTO decisions,accepted
 FROM unnest(diagnostic) aid JOIN LATERAL(SELECT dd.* FROM review.item i JOIN review.decision dd ON dd.item_id=i.id WHERE i.subject_record_id=aid AND dd.decided_at<=system_at ORDER BY dd.decided_at DESC,dd.id DESC LIMIT 1) d ON true;
 SELECT coalesce(array_agg(DISTINCT id),'{}') INTO endpoints FROM (
 SELECT subject_id id FROM fact.assertion WHERE id=ANY(accepted) UNION SELECT object_id FROM fact.assertion WHERE id=ANY(accepted)) e;
 IF EXISTS(SELECT id FROM unnest(endpoints) id EXCEPT SELECT id FROM core.records_at(source_at,system_at)) THEN RAISE EXCEPTION 'accepted link endpoint closure unavailable'; END IF;
 SELECT coalesce(array_agg(cl.id),'{}'),coalesce(array_agg(cl.passage_id),'{}') INTO claims,passages FROM fact.claim cl WHERE cl.id=ANY(endpoints);
 -- Include only source rows reachable through accepted direct links; project attributes alone never admit money.
 SELECT coalesce(array_agg(id),'{}') INTO recs FROM (
 SELECT r.id FROM core.records_at(source_at,system_at) r WHERE r.id=project OR r.id=ANY(endpoints)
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
 SELECT coalesce(array_agg(DISTINCT rid),'{}') INTO rds FROM (
 SELECT reading_id rid FROM core.record WHERE id=ANY(recs) OR id=ANY(diagnostic)
 UNION SELECT reading_id FROM doc.passage WHERE id=ANY(passages)) rs;
 IF EXISTS(SELECT FROM doc.passage p WHERE p.id=ANY(passages) AND NOT EXISTS(SELECT FROM core.readings_at(system_at) rd JOIN core._occurrences(source_at,system_at) oc ON oc.edition_id=rd.edition_id WHERE rd.id=p.reading_id)) THEN RAISE EXCEPTION 'passage generation unavailable'; END IF;
 reps:=jsonb_build_object('records',to_jsonb(recs),'evidence',to_jsonb(evidence),'documents',to_jsonb(docs),'passages',to_jsonb(passages),
 'pages',(SELECT coalesce(jsonb_agg(DISTINCT jsonb_build_object('reading_id',reading_id,'page_no',page_no)),'[]') FROM doc.passage WHERE id=ANY(passages) AND page_no IS NOT NULL),
 'tables','[]'::jsonb,'cells','[]'::jsonb,'chunks','[]'::jsonb,'chunk_passages','[]'::jsonb,'embeddings','[]'::jsonb,
 'project_roots',jsonb_build_array(project),'project_links',to_jsonb(diagnostic));
 body:=serve._canonical_manifest(jsonb_build_object('version',2,'source_asof',c->'source_asof','system_asof',c->'system_asof','catalogue','{}'::jsonb,
 'readings',to_jsonb(rds),'captures',caps,'decisions',to_jsonb(decisions),'representations',reps,'selected_results','[]'::jsonb));
 IF serve._manifest_entries(body)>100000 OR octet_length(body::text)
 + (SELECT coalesce(sum(octet_length(to_jsonb(r)::text)+octet_length(coalesce(to_jsonb(cl)::text,''))+octet_length(coalesce(to_jsonb(m)::text,''))+octet_length(coalesce(to_jsonb(n)::text,''))+octet_length(coalesce(to_jsonb(st)::text,''))),0) FROM core.record r LEFT JOIN fact.claim cl ON cl.id=r.id LEFT JOIN fact.money_flow m ON m.id=r.id LEFT JOIN entity.entity_name n ON n.id=r.id LEFT JOIN fact.statement st ON st.id=r.id WHERE r.id=ANY(recs))
 + (SELECT coalesce(sum(octet_length(text)),0) FROM doc.passage WHERE id=ANY(passages))>8388608 THEN RAISE EXCEPTION 'project byte bound exceeded' USING ERRCODE='54000'; END IF;
 digest:=serve._digest(body);
 INSERT INTO serve.evidence_manifest VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,(c->>'task_id')::uuid,(c->>'agent_run_id')::uuid,digest,body);
 RETURN digest;
END $$;

CREATE FUNCTION agent_v.project_manifest(c jsonb,sha text) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 PERFORM serve._capability('rail_record_reader');
 RETURN serve._manifest(c,sha);
END $$;
CREATE FUNCTION agent_v.project_links(c jsonb,sha text,ids uuid[]) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; result jsonb;
BEGIN
 PERFORM serve._capability('rail_record_reader'); b:=serve._manifest(c,sha);
 IF ids IS NULL OR cardinality(ids)>256 OR array_position(ids,NULL) IS NOT NULL THEN RAISE EXCEPTION 'project link read bound'; END IF;
 SELECT coalesce(jsonb_agg(jsonb_build_object('assertion_id',a.id,'subject_id',a.subject_id,'predicate',a.predicate,'object_id',a.object_id,
 'status',CASE WHEN review.project_decision_accepted(d.id) THEN 'human_accepted' WHEN d.label IN ('no','not_about') THEN 'rejected' WHEN d.label IN ('partial','unsure') THEN d.label ELSE 'undecided' END,
 'basis',d.basis,'decision_id',d.id) ORDER BY a.id),'[]') INTO result FROM fact.assertion a
 LEFT JOIN LATERAL(SELECT dd.* FROM review.item i JOIN review.decision dd ON dd.item_id=i.id WHERE i.subject_record_id=a.id AND b->'decisions' @> jsonb_build_array(dd.id) ORDER BY dd.decided_at DESC,dd.id DESC LIMIT 1) d ON true
 WHERE a.id=ANY(ids) AND b#>'{representations,project_links}' @> jsonb_build_array(a.id);
 RETURN result;
END $$;
CREATE FUNCTION agent_v.project_sources(c jsonb,sha text) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; result jsonb;
BEGIN
 PERFORM serve._capability('rail_record_reader'); b:=serve._manifest(c,sha);
 SELECT coalesce(jsonb_agg(DISTINCT jsonb_build_object('source_id',f.id,'evidence_id',ev.id,'kind',CASE WHEN r.kind='claim' THEN 'passage' ELSE 'record_field' END,
 'title',ds.title,'publisher',src.publisher_label,'edition_ref',ed.id::text,'known_from',to_char(f.captured_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
 'locator',jsonb_build_object('page',NULL,'page_size_pt',NULL,'boxes_pt','[]'::jsonb,'boxes_norm','[]'::jsonb,'char_offsets',jsonb_build_object('start',coalesce((ev.selector->>'char_start')::integer,0),'end',coalesce((ev.selector->>'char_end')::integer,0)),'selector',ev.selector),
 'retention',ev.retention,'display',ev.display,'strength',ev.strength,'publisher_url',f.requested_uri,'flags','[]'::jsonb,'role','context')),'[]') INTO result
 FROM jsonb_to_recordset(b->'captures') cap(record_id uuid,reading_id uuid,fetch_id uuid)
 JOIN core.record r ON r.id=cap.record_id JOIN core.reading rd ON rd.id=cap.reading_id
 JOIN core.edition ed ON ed.id=rd.edition_id JOIN raw.fetch f ON f.id=cap.fetch_id
 JOIN core.dataset ds ON ds.id=ed.dataset_id JOIN raw.source src ON src.id=ds.source_id JOIN raw.evidence ev ON ev.id=r.evidence_id
 WHERE b#>'{representations,evidence}' @> jsonb_build_array(ev.id) AND ev.display<>'link_only' AND ev.retention<>'metadata_only';
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION agent_v.project_sources(jsonb,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.project_sources(jsonb,text) TO rail_record_reader;
REVOKE ALL ON FUNCTION agent_v.project_candidates(timestamptz,timestamptz,text,integer),serve.register_project_manifest(jsonb,uuid),agent_v.project_manifest(jsonb,text),agent_v.project_links(jsonb,text,uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.project_candidates(timestamptz,timestamptz,text,integer),agent_v.project_manifest(jsonb,text),agent_v.project_links(jsonb,text,uuid[]) TO rail_record_reader;
GRANT EXECUTE ON FUNCTION serve.register_project_manifest(jsonb,uuid) TO rail_result_writer;
RESET ROLE;
SET ROLE view_owner;
REVOKE CREATE ON SCHEMA agent_v FROM data_owner;
RESET ROLE;
