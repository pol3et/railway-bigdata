SET ROLE view_owner;
GRANT CREATE ON SCHEMA agent_v TO data_owner;
GRANT EXECUTE ON FUNCTION agent_v.records_at(timestamptz,timestamptz) TO data_owner;
RESET ROLE;
-- EP / K8,K12: expand exact family members inside TC's existing snapshot.
SET ROLE data_owner;
CREATE FUNCTION doc.selected_manifests(source_asof timestamptz,system_asof timestamptz)
RETURNS TABLE(document_id uuid,sha text,body jsonb)
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT d.id,m.sha256,m.body FROM doc.document d JOIN raw.manifest m ON m.sha256=d.generation_manifest_sha
 WHERE EXISTS(SELECT FROM core._occurrences(source_asof,system_asof) oc WHERE oc.edition_id=d.edition_id)
$$;
CREATE FUNCTION doc.selected_generations(source_asof timestamptz,system_asof timestamptz)
RETURNS TABLE(document_id uuid,family text,sha text,body jsonb)
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT d.document_id,f.key,g.sha256,g.body FROM doc.selected_manifests(source_asof,system_asof) d
 CROSS JOIN LATERAL jsonb_each_text(d.body->'families') f JOIN raw.manifest g ON g.sha256=f.value
$$;
CREATE FUNCTION doc.selected_members(source_asof timestamptz,system_asof timestamptz)
RETURNS TABLE(document_id uuid,family text,id uuid)
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT g.document_id,g.family,(x->>'id')::uuid FROM doc.selected_generations(source_asof,system_asof) g,
 LATERAL jsonb_array_elements(g.body->'members') x
$$;
CREATE FUNCTION doc.manifest_candidates(source_asof timestamptz,system_asof timestamptz) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 WITH gen AS MATERIALIZED (SELECT * FROM doc.selected_generations(source_asof,system_asof)),
 members AS MATERIALIZED (SELECT * FROM doc.selected_members(source_asof,system_asof)),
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
 'document_manifests',(SELECT coalesce(jsonb_agg(jsonb_build_object('document_id',document_id,'sha',sha)),'[]') FROM doc.selected_manifests(source_asof,system_asof)),
 'input_manifests',(SELECT coalesce(jsonb_agg(DISTINCT sha),'[]') FROM (
   SELECT body->>'input_manifest_sha' sha FROM gen UNION SELECT input_manifest_sha FROM core.reading r JOIN readings rd ON rd.id=r.id) q WHERE sha IS NOT NULL),
 'documents',(SELECT coalesce(jsonb_agg(document_id),'[]') FROM doc.selected_manifests(source_asof,system_asof)),
 'passages',(SELECT coalesce(jsonb_agg(id),'[]') FROM passages),
 'pages',(SELECT coalesce(jsonb_agg(x),'[]') FROM pages),
 'tables',(SELECT coalesce(jsonb_agg(id),'[]') FROM tables),
 'cells',(SELECT coalesce(jsonb_agg(jsonb_build_object('table_id',c.table_id,'r',c.r,'c',c.c)),'[]') FROM doc.table_cell c JOIN tables t ON t.id=c.table_id),
 'chunks',(SELECT coalesce(jsonb_agg(id),'[]') FROM chunks),
 'chunk_passages',(SELECT coalesce(jsonb_agg(jsonb_build_object('chunk_id',cp.chunk_id,'passage_id',cp.passage_id)),'[]') FROM doc.chunk_passage cp JOIN chunks ch ON ch.id=cp.chunk_id),
 'embeddings',(SELECT coalesce(jsonb_agg(x),'[]') FROM gen g,LATERAL jsonb_array_elements(g.body->'embedding_keys') x WHERE g.family='chunks_embeddings'),
 'evidence',(SELECT coalesce(jsonb_agg(id),'[]') FROM evidence WHERE id IS NOT NULL)))
$$;
REVOKE ALL ON FUNCTION doc.selected_manifests(timestamptz,timestamptz),doc.selected_generations(timestamptz,timestamptz),
 doc.selected_members(timestamptz,timestamptz),doc.manifest_candidates(timestamptz,timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION doc.selected_manifests(timestamptz,timestamptz),doc.selected_generations(timestamptz,timestamptz),
 doc.selected_members(timestamptz,timestamptz),doc.manifest_candidates(timestamptz,timestamptz) TO view_owner;
RESET ROLE;
SET ROLE data_owner;
CREATE OR REPLACE FUNCTION serve._manifest_candidates(family text,source_asof timestamptz,system_asof timestamptz) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb; rds uuid[]; recs uuid[]; caps jsonb; reps jsonb; cat jsonb;
BEGIN
 IF family='catalogue' THEN
  SELECT jsonb_build_object(
   'metrics',(SELECT coalesce(jsonb_agg(id),'[]') FROM agent_v.catalog_entries_at(system_asof)),
   'bindings',(SELECT coalesce(jsonb_agg(id),'[]') FROM agent_v.bindings_at(system_asof)),
   'semantics',(SELECT coalesce(jsonb_agg(DISTINCT semantics_id),'[]') FROM agent_v.bindings_at(system_asof)),
   'policies',(SELECT coalesce(jsonb_agg(id),'[]') FROM catalog.preference_policy WHERE recorded_at<=system_asof),
   'rules',(SELECT coalesce(jsonb_agg(jsonb_build_object('policy_id',r.policy_id,'ordinal',r.ordinal)),'[]')
      FROM catalog.preference_rule r JOIN catalog.preference_policy p ON p.id=r.policy_id WHERE p.recorded_at<=system_asof),
   'terms',(SELECT coalesce(jsonb_agg(id),'[]') FROM catalog.term WHERE status='accepted' AND recorded_at<=system_asof),
   'series',(SELECT coalesce(jsonb_agg(id),'[]') FROM stats.series WHERE created_at<=system_asof)
  ) INTO cat;
  result:=jsonb_build_object('catalogue',cat);
 ELSIF family IN ('statistics','records') THEN
  IF family='statistics' THEN
   SELECT coalesce(jsonb_agg(to_jsonb(o)),'[]'),coalesce(array_agg(o.record_id),'{}'),coalesce(array_agg(DISTINCT o.reading_id),'{}')
   INTO caps,recs,rds FROM agent_v.observation_occurrences(source_asof,system_asof) o;
  ELSE
   SELECT coalesce(jsonb_agg(jsonb_build_object('record_id',r.id,'reading_id',r.reading_id,'fetch_id',oc.fetch_id)),'[]'),
    coalesce(array_agg(r.id),'{}'),coalesce(array_agg(DISTINCT r.reading_id),'{}') INTO caps,recs,rds
   FROM agent_v.records_at(source_asof,system_asof) r JOIN core.reading rd ON rd.id=r.reading_id
   JOIN LATERAL(SELECT o.fetch_id FROM core._occurrences(source_asof,system_asof) o WHERE o.edition_id=rd.edition_id
    ORDER BY o.source_time DESC,o.captured_at DESC,o.fetch_id DESC LIMIT 1) oc ON true;
  END IF;
  SELECT jsonb_build_object('records',to_jsonb(recs),'evidence',coalesce(jsonb_agg(DISTINCT ev),'[]')) INTO reps FROM (
   SELECT r.evidence_id ev FROM core.record r WHERE r.id=ANY(recs) AND family='records'
   UNION SELECT m.evidence_id FROM stats.edition_observation m
    JOIN jsonb_to_recordset(caps) c(record_id uuid,reading_id uuid) ON c.reading_id=m.reading_id AND c.record_id=m.observation_id
    WHERE family='statistics') q;
  reps:=reps||jsonb_build_object('input_manifests',(SELECT coalesce(jsonb_agg(DISTINCT input_manifest_sha),'[]') FROM core.reading WHERE id=ANY(rds) AND input_manifest_sha IS NOT NULL));
  result:=jsonb_build_object('readings',to_jsonb(rds),'captures',caps,'representations',reps);
 ELSIF family='documents' THEN
  result:=doc.manifest_candidates(source_asof,system_asof);
 ELSIF family='decisions' THEN
  SELECT jsonb_build_object('decisions',coalesce(jsonb_agg(s.decision_id),'[]')) INTO result
  FROM fact.link_status_at(system_asof) s JOIN core.records_at(source_asof,system_asof,'assertion') r ON r.id=s.assertion_id
  WHERE s.decision_id IS NOT NULL;
 ELSE RAISE EXCEPTION 'unknown manifest family' USING ERRCODE='22023'; END IF;
 IF octet_length(result::text)>8388608 OR serve._manifest_entries(result)>100000 THEN
  RAISE EXCEPTION 'manifest candidate bound exceeded' USING ERRCODE='54000';
 END IF;
 RETURN serve._canonical_manifest(result);
END $$;
CREATE OR REPLACE FUNCTION serve._manifest_closure(body jsonb) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE reps jsonb:=body->'representations';
BEGIN
 IF EXISTS(SELECT FROM jsonb_array_elements(body->'captures') x WHERE NOT body->'readings' @> jsonb_build_array(x->'reading_id')
  OR NOT reps->'records' @> jsonb_build_array(x->'record_id'))
 OR EXISTS(SELECT FROM jsonb_array_elements(reps->'records') x WHERE NOT EXISTS(
  SELECT FROM jsonb_array_elements(body->'captures') cap WHERE cap->'record_id'=x))
 OR EXISTS(SELECT FROM doc.passage p WHERE reps->'passages' @> jsonb_build_array(p.id)
  AND (NOT body->'readings' @> jsonb_build_array(p.reading_id) OR NOT reps->'documents' @> jsonb_build_array(p.document_id)
   OR NOT reps->'evidence' @> jsonb_build_array(p.evidence_id)
   OR (p.page_no IS NOT NULL AND NOT reps->'pages' @> jsonb_build_array(jsonb_build_object('reading_id',p.reading_id,'page_no',p.page_no)))))
 OR EXISTS(SELECT FROM doc.document d WHERE reps->'documents' @> jsonb_build_array(d.id)
  AND NOT EXISTS(SELECT FROM core.reading rd WHERE rd.edition_id=d.edition_id AND body->'readings' @> jsonb_build_array(rd.id)))
 OR EXISTS(SELECT FROM doc.chunk ch WHERE reps->'chunks' @> jsonb_build_array(ch.id)
  AND (NOT body->'readings' @> jsonb_build_array(ch.reading_id) OR NOT reps->'documents' @> jsonb_build_array(ch.document_id)))
 OR EXISTS(SELECT FROM doc.doc_table t WHERE reps->'tables' @> jsonb_build_array(t.id)
  AND (NOT body->'readings' @> jsonb_build_array(t.reading_id) OR NOT reps->'documents' @> jsonb_build_array(t.document_id)))
 OR EXISTS(SELECT FROM jsonb_array_elements(reps->'cells') x WHERE NOT reps->'tables' @> jsonb_build_array(x->'table_id'))
 OR EXISTS(SELECT FROM jsonb_array_elements(reps->'embeddings') x WHERE NOT reps->'chunks' @> jsonb_build_array(x->'chunk_id'))
 OR EXISTS(SELECT FROM jsonb_array_elements(reps->'chunk_passages') x WHERE NOT reps->'chunks' @> jsonb_build_array(x->'chunk_id')
   OR NOT reps->'passages' @> jsonb_build_array(x->'passage_id')) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
END $$;

CREATE OR REPLACE FUNCTION serve.register_manifest(c jsonb,body jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE candidate jsonb; allowed jsonb:='{}'; family text; k text; v jsonb; prior serve.evidence_manifest;
 digest text; selection jsonb; result serve.derived_result; previous jsonb; widget serve.widget_version; continuation record;
BEGIN
 PERFORM serve._capability('rail_result_writer');
 PERFORM serve._context(c);
 PERFORM conv.guard_run(c,NULL);
 PERFORM serve._keys(body,ARRAY['version','source_asof','system_asof','catalogue','readings','captures','decisions','representations','selected_results'],
 ARRAY['version','source_asof','system_asof','catalogue','readings','captures','decisions','representations','selected_results']);
 IF body->'version'<>'2'::jsonb OR c->>'task_id' IS NULL OR c->>'agent_run_id' IS NULL
 OR (body->>'source_asof')::timestamptz IS DISTINCT FROM (c->>'source_asof')::timestamptz
 OR (body->>'system_asof')::timestamptz IS DISTINCT FROM (c->>'system_asof')::timestamptz
 OR jsonb_typeof(body->'selected_results')<>'array' THEN
  RAISE EXCEPTION 'invalid manifest scope/version/times' USING ERRCODE='22023';
 END IF;
 IF octet_length(body::text)>8388608 OR serve._manifest_entries(body)>100000 THEN
  RAISE EXCEPTION 'manifest bound exceeded' USING ERRCODE='54000';
 END IF;
 body:=serve._canonical_manifest(body);
 digest:=serve._digest(body);
 PERFORM pg_advisory_xact_lock(hashtextextended('manifest:'||(c->>'workspace_id')||(c->>'conversation_id')||(c->>'task_id'),0));
 SELECT * INTO prior FROM serve.evidence_manifest WHERE workspace_id=(c->>'workspace_id')::uuid
 AND conversation_id=(c->>'conversation_id')::uuid AND task_id=(c->>'task_id')::uuid
 AND agent_run_id=(c->>'agent_run_id')::uuid;
 IF prior.sha IS NOT NULL THEN
  IF prior.sha<>digest OR prior.agent_run_id<>(c->>'agent_run_id')::uuid THEN
   RAISE EXCEPTION 'task manifest is already frozen' USING ERRCODE='42501';
  END IF;
  RETURN digest;
 END IF;
 -- A new run may only continue its explicitly claimed saved choice. Its
 -- frozen corpus/clocks cannot change; only selected-result closure can grow.
 IF EXISTS(SELECT FROM serve.evidence_manifest m WHERE m.workspace_id=(c->>'workspace_id')::uuid
  AND m.conversation_id=(c->>'conversation_id')::uuid AND m.task_id=(c->>'task_id')::uuid) THEN
  SELECT m.body,r.id result_id,m.sha INTO continuation
  FROM conv.widget_edit_task t JOIN serve.derived_result r
   ON r.handle=t.payload->>'manifest_handle' AND r.agent_run_id=t.origin_run_id
   AND r.workspace_id=t.workspace_id AND r.conversation_id=t.conversation_id AND r.revoked_at IS NULL
  JOIN serve.evidence_manifest m ON m.workspace_id=t.workspace_id AND m.conversation_id=t.conversation_id
   AND m.task_id=t.task_id AND m.agent_run_id=t.origin_run_id AND m.sha=r.evidence_manifest_sha
  WHERE t.workspace_id=(c->>'workspace_id')::uuid AND t.conversation_id=(c->>'conversation_id')::uuid
   AND t.task_id=(c->>'task_id')::uuid AND t.claimed_run_id=(c->>'agent_run_id')::uuid
   AND register_manifest.body->'selected_results' @> jsonb_build_array(jsonb_build_object('result_id',r.id,'manifest_sha',m.sha,'widget_ref',NULL))
  ORDER BY t.question_id LIMIT 1;
  IF NOT FOUND OR body-'selected_results' IS DISTINCT FROM continuation.body-'selected_results' THEN
   RAISE EXCEPTION 'continuation must select the unchanged frozen task' USING ERRCODE='42501';
  END IF;
 END IF;
 FOREACH family IN ARRAY ARRAY['catalogue','statistics','records','documents','decisions'] LOOP
  candidate:=serve._manifest_candidates(family,(body->>'source_asof')::timestamptz,(body->>'system_asof')::timestamptz);
  allowed:=serve._merge_manifest(allowed,candidate);
 END LOOP;
 -- An explicitly selected saved result pins its own identity and entire earlier
 -- manifest. Merely being in the same conversation grants no closure.
 FOR selection IN SELECT * FROM jsonb_array_elements(body->'selected_results') LOOP
  PERFORM serve._keys(selection,ARRAY['result_id','manifest_sha','widget_ref'],ARRAY['result_id','manifest_sha']);
  IF NOT selection ? 'widget_ref' THEN RAISE EXCEPTION 'widget_ref required (nullable)' USING ERRCODE='22023'; END IF;
  SELECT * INTO result FROM serve.derived_result WHERE id=(selection->>'result_id')::uuid
   AND workspace_id=(c->>'workspace_id')::uuid AND conversation_id=(c->>'conversation_id')::uuid AND revoked_at IS NULL;
  IF result.id IS NULL OR result.evidence_manifest_sha IS DISTINCT FROM selection->>'manifest_sha' THEN
   RAISE EXCEPTION 'selected result manifest refused' USING ERRCODE='42501';
  END IF;
  IF selection->'widget_ref' IS NOT NULL AND selection->'widget_ref'<>'null'::jsonb THEN
   PERFORM serve._keys(selection->'widget_ref',ARRAY['widget_id','version','render_hash'],ARRAY['widget_id','version','render_hash']);
   SELECT * INTO widget FROM serve.widget_version WHERE workspace_id=result.workspace_id
    AND widget_id=(selection#>>'{widget_ref,widget_id}')::uuid AND version=(selection#>>'{widget_ref,version}')::integer
    AND result_id=result.id;
   -- The host verifies render_hash using the compiler for this pinned version.
   -- It is not the widget spec_hash; SQL validates and pins the version/result.
   IF widget.widget_id IS NULL OR coalesce(selection#>>'{widget_ref,render_hash}','') !~ '^[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'selected widget identity refused' USING ERRCODE='42501';
   END IF;
  END IF;
  SELECT DISTINCT m.body INTO STRICT previous FROM serve.evidence_manifest m WHERE m.workspace_id=result.workspace_id
   AND m.conversation_id=result.conversation_id AND m.sha=result.evidence_manifest_sha;
  previous:=serve._merge_manifest(previous,jsonb_build_object('representations',jsonb_build_object('document_manifests','[]'::jsonb,'input_manifests','[]'::jsonb)));
  PERFORM serve._manifest_subset(previous-'version'-'source_asof'-'system_asof'-'selected_results',
   body-'version'-'source_asof'-'system_asof'-'selected_results');
  allowed:=serve._merge_manifest(allowed,previous-'version'-'source_asof'-'system_asof'-'selected_results');
 END LOOP;
 PERFORM serve._manifest_subset(body-'version'-'source_asof'-'system_asof'-'selected_results',allowed);
 PERFORM serve._manifest_closure(body);
 INSERT INTO serve.evidence_manifest VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,
  (c->>'task_id')::uuid,(c->>'agent_run_id')::uuid,digest,body);
 RETURN digest;
END $$;
RESET ROLE;
SET ROLE view_owner;
CREATE OR REPLACE FUNCTION agent_v.observations_at(source_asof timestamptz,system_asof timestamptz)
RETURNS TABLE(series_id uuid,period_key text,state text,record_id uuid,value_num numeric,value_raw text,
 value_status text,cell_flags text[],missing_reason text,flags text[],known_from timestamptz,
 known_from_basis text,evidence_id uuid,reading_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT o.series_id,o.period_key,'present'::text,o.record_id,o.value_num,o.value_raw,
  o.value_status,o.cell_flags,o.missing_reason,o.flags,o.known_from,o.known_from_basis,o.evidence_id,o.reading_id
 FROM stats.observations_at(NULL,source_asof,system_asof) o JOIN core.reading r ON r.id=o.reading_id AND r.input_manifest_sha IS NOT NULL
$$;
CREATE OR REPLACE FUNCTION agent_v.observation_occurrences(source_asof timestamptz,system_asof timestamptz)
RETURNS TABLE(record_id uuid,reading_id uuid,fetch_id uuid) LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT m.observation_id,m.reading_id,m.fetch_id FROM stats._memberships_with_occurrences(NULL,source_asof,system_asof) m
 JOIN core.reading r ON r.id=m.reading_id AND r.input_manifest_sha IS NOT NULL WHERE m.state='present'
$$;
CREATE OR REPLACE FUNCTION agent_v.records_at(source_asof timestamptz,system_asof timestamptz)
RETURNS SETOF core.record LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT r.* FROM core.records_at(source_asof,system_asof) r JOIN core.reading rd ON rd.id=r.reading_id AND rd.input_manifest_sha IS NOT NULL
 WHERE (r.kind<>'claim' OR EXISTS(SELECT FROM doc.selected_members(source_asof,system_asof) m WHERE m.family='claims' AND m.id=r.id))
 AND (r.kind<>'statement' OR NOT EXISTS(SELECT FROM fact.claim cl WHERE cl.statement_id=r.id)
 OR EXISTS(SELECT FROM fact.claim cl JOIN doc.selected_members(source_asof,system_asof) m ON m.id=cl.id AND m.family='claims' WHERE cl.statement_id=r.id))
$$;
CREATE OR REPLACE FUNCTION agent_v.document_readings() RETURNS TABLE(id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT jsonb_array_elements_text(doc.manifest_candidates(statement_timestamp(),statement_timestamp())->'readings')::uuid
$$;
CREATE OR REPLACE VIEW agent_v.passages WITH(security_barrier=true) AS
 SELECT p.* FROM doc.passage p JOIN doc.selected_members(statement_timestamp(),statement_timestamp()) m ON m.id=p.id AND m.family='passages';
CREATE OR REPLACE VIEW agent_v.tables WITH(security_barrier=true) AS
 SELECT t.* FROM doc.doc_table t JOIN doc.selected_members(statement_timestamp(),statement_timestamp()) m ON m.id=t.id AND m.family='tables';
CREATE OR REPLACE VIEW agent_v.chunks WITH(security_barrier=true) AS
 SELECT c.id,c.reading_id,c.ordinal,c.document_id,c.search_text,c.heading_path,c.language,c.search_cfg,c.token_count,c.lex FROM doc.chunk c JOIN doc.selected_members(statement_timestamp(),statement_timestamp()) m ON m.id=c.id AND m.family='chunks_embeddings';
CREATE OR REPLACE VIEW agent_v.pages WITH(security_barrier=true) AS
 SELECT p.* FROM doc.page p WHERE EXISTS(SELECT FROM doc.selected_generations(statement_timestamp(),statement_timestamp()) g
 WHERE g.body->'pages' @> jsonb_build_array(jsonb_build_object('reading_id',p.reading_id,'page_no',p.page_no)));
CREATE OR REPLACE VIEW agent_v.chunk_embeddings WITH(security_barrier=true) AS
 SELECT e.* FROM doc.chunk_embedding e JOIN agent_v.chunks c ON c.id=e.chunk_id WHERE e.state='ready'
 AND EXISTS(SELECT FROM doc.selected_generations(statement_timestamp(),statement_timestamp()) g
 WHERE g.family='chunks_embeddings' AND g.body->'embedding_keys' @> jsonb_build_array(jsonb_build_object('chunk_id',e.chunk_id,'model',e.model,'model_revision',e.model_revision)));
RESET ROLE;
SET ROLE data_owner;
CREATE OR REPLACE FUNCTION agent_v.manifest_rows(c jsonb,sha text,family text,ids uuid[]) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; reps jsonb; result jsonb;
BEGIN
 IF family NOT IN ('records','passages','chunks','tables','cells','evidence') THEN
  RAISE EXCEPTION 'unknown manifest row family' USING ERRCODE='22023';
 END IF;
 IF family='records' THEN PERFORM serve._capability('rail_record_reader');
 ELSIF family='evidence' THEN
  IF NOT pg_has_role(core._actor(),'rail_record_reader','USAGE') THEN PERFORM serve._capability('rail_document_reader'); END IF;
 ELSE PERFORM serve._capability('rail_document_reader'); END IF;
 b:=serve._manifest(c,sha); reps:=b->'representations';
 IF ids IS NULL OR cardinality(ids)>256 OR array_position(ids,NULL) IS NOT NULL THEN
  RAISE EXCEPTION 'manifest read limit exceeded' USING ERRCODE='22023';
 END IF;
 IF family='records' THEN
  SELECT coalesce(jsonb_agg(to_jsonb(r)||jsonb_build_object('data',
   CASE r.kind WHEN 'money_flow' THEN to_jsonb(m)||jsonb_build_object('amount',m.amount::text,'label',
    CASE WHEN m.kind='contribution_reported' THEN 'EU contribution as reported; finality unknown' ELSE m.kind END)
   WHEN 'statement' THEN to_jsonb(s) WHEN 'claim' THEN to_jsonb(cl) WHEN 'assertion' THEN to_jsonb(a)
   WHEN 'project' THEN to_jsonb(p) WHEN 'entity' THEN to_jsonb(en) WHEN 'funding_record' THEN to_jsonb(fr)
   WHEN 'contract' THEN to_jsonb(ct) WHEN 'organisation' THEN to_jsonb(org)
   WHEN 'entity_name' THEN to_jsonb(n) WHEN 'entity_identifier' THEN to_jsonb(i) WHEN 'party_role' THEN to_jsonb(pr)
   WHEN 'observation' THEN to_jsonb(o)||jsonb_build_object('value_num',o.value_num::text) ELSE NULL END) ORDER BY r.id),'[]') INTO result
  FROM core.record r LEFT JOIN fact.money_flow m ON m.id=r.id LEFT JOIN fact.statement s ON s.id=r.id
   LEFT JOIN fact.claim cl ON cl.id=r.id LEFT JOIN fact.assertion a ON a.id=r.id LEFT JOIN entity.project p ON p.id=r.id
   LEFT JOIN entity.entity en ON en.id=r.id LEFT JOIN entity.funding_record fr ON fr.id=r.id
   LEFT JOIN entity.contract ct ON ct.id=r.id LEFT JOIN entity.organisation org ON org.id=r.id
   LEFT JOIN entity.entity_name n ON n.id=r.id LEFT JOIN entity.entity_identifier i ON i.id=r.id
   LEFT JOIN entity.party_role pr ON pr.id=r.id LEFT JOIN stats.observation o ON o.id=r.id
  WHERE r.id=ANY(ids) AND reps->'records' @> jsonb_build_array(r.id);
 ELSIF family='passages' THEN
  SELECT coalesce(jsonb_agg(to_jsonb(p)||jsonb_build_object('width_pt',pg.width_pt,'height_pt',pg.height_pt,
    'page_status',pg.status,'title',d.title,'issuer_label',d.issuer_label,'issued_date',lower(d.issued_period),
    'selector',e.selector,'document_display',d.display,'document_retention',d.retention,'source_state',s.state) ORDER BY p.id),'[]') INTO result
  FROM doc.passage p JOIN doc.document d ON d.id=p.document_id AND reps->'documents' @> jsonb_build_array(d.id)
   JOIN raw.evidence e ON e.id=p.evidence_id AND reps->'evidence' @> jsonb_build_array(e.id)
   JOIN admin.v_storage s ON s.sha256=d.artifact_sha
   LEFT JOIN doc.page pg ON pg.reading_id=p.reading_id AND pg.page_no=p.page_no
    AND reps->'pages' @> jsonb_build_array(jsonb_build_object('reading_id',pg.reading_id,'page_no',pg.page_no))
  WHERE p.id=ANY(ids) AND reps->'passages' @> jsonb_build_array(p.id)
   AND p.display<>'link_only' AND p.retention<>'metadata_only' AND p.strength<>'generated'
   AND d.display<>'link_only' AND d.retention<>'metadata_only' AND s.state='present';
 ELSIF family='chunks' THEN
  SELECT coalesce(jsonb_agg((to_jsonb(ch)-'lex')||jsonb_build_object('passages',(
   SELECT coalesce(jsonb_agg(to_jsonb(cp) ORDER BY cp.ordinal),'[]') FROM doc.chunk_passage cp
   WHERE cp.chunk_id=ch.id AND reps->'chunk_passages' @> jsonb_build_array(jsonb_build_object('chunk_id',cp.chunk_id,'passage_id',cp.passage_id))
   AND reps->'passages' @> jsonb_build_array(cp.passage_id))) ORDER BY ch.id),'[]') INTO result
  FROM doc.chunk ch JOIN doc.document d ON d.id=ch.document_id
  WHERE ch.id=ANY(ids) AND reps->'chunks' @> jsonb_build_array(ch.id) AND reps->'documents' @> jsonb_build_array(d.id)
   AND d.display<>'link_only' AND d.retention<>'metadata_only';
 ELSIF family='tables' THEN
  SELECT coalesce(jsonb_agg(to_jsonb(t) ORDER BY t.id),'[]') INTO result FROM doc.doc_table t
  WHERE t.id=ANY(ids) AND reps->'tables' @> jsonb_build_array(t.id)
  AND EXISTS(SELECT FROM doc.passage p JOIN doc.document d ON d.id=p.document_id JOIN admin.v_storage s ON s.sha256=d.artifact_sha WHERE p.id=t.passage_id AND p.display<>'link_only' AND p.retention<>'metadata_only' AND p.strength<>'generated' AND d.display<>'link_only' AND d.retention<>'metadata_only' AND s.state='present');
 ELSIF family='cells' THEN
  -- ids are table IDs; each returned composite cell key must also be pinned.
  SELECT coalesce(jsonb_agg(to_jsonb(cell)||jsonb_build_object('value_num',cell.value_num::text) ORDER BY cell.table_id,cell.r,cell.c),'[]') INTO result
  FROM doc.table_cell cell WHERE cell.table_id=ANY(ids)
   AND reps->'cells' @> jsonb_build_array(jsonb_build_object('table_id',cell.table_id,'r',cell.r,'c',cell.c))
   AND EXISTS(SELECT FROM jsonb_array_elements(agent_v.manifest_rows(c,sha,'tables',ARRAY[cell.table_id])));
 ELSE
  SELECT coalesce(jsonb_agg(to_jsonb(e) ORDER BY e.id),'[]') INTO result FROM raw.evidence e
  WHERE e.id=ANY(ids) AND reps->'evidence' @> jsonb_build_array(e.id)
   AND e.display<>'link_only' AND e.retention<>'metadata_only';
 END IF;
 RETURN result;
END $$;

GRANT EXECUTE ON FUNCTION serve._manifest(jsonb,text),serve._capability(text),core._actor(),serve._context(jsonb,boolean),serve._keys(jsonb,text[],text[]) TO view_owner;
RESET ROLE;
ALTER FUNCTION agent_v.manifest_rows(jsonb,text,text,uuid[]) OWNER TO view_owner;
SET ROLE view_owner;
REVOKE CREATE ON SCHEMA agent_v FROM data_owner;
RESET ROLE;
