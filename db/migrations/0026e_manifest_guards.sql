-- TC / K8: all task reads filter pinned identities before joins and ranking.
SET ROLE data_owner;
CREATE FUNCTION agent_v.manifest_rows(c jsonb,sha text,family text,ids uuid[]) RETURNS jsonb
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
  AND EXISTS(SELECT FROM jsonb_array_elements(agent_v.manifest_rows(c,sha,'passages',ARRAY[t.passage_id])));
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

CREATE FUNCTION agent_v.manifest_search(c jsonb,sha text,args jsonb,vector jsonb DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; reps jsonb; keyword jsonb; dense jsonb:='[]'; merged jsonb; considered integer;
 query text; max_hits integer; query_vec public.vector; query_dimension integer;
BEGIN
 PERFORM serve._capability('rail_document_reader');
 b:=serve._manifest(c,sha); reps:=b->'representations';
 PERFORM serve._keys(args,ARRAY['query','document_id','project_id','language','doc_type','date_from','date_to','limit'],ARRAY['query']);
 query:=args->>'query';
 IF char_length(btrim(query)) NOT BETWEEN 1 AND 240 OR (args ? 'limit' AND jsonb_typeof(args->'limit')<>'number') THEN
  RAISE EXCEPTION 'invalid search bounds' USING ERRCODE='22023';
 END IF;
 max_hits:=coalesce((args->>'limit')::integer,20);
 IF max_hits NOT BETWEEN 1 AND 50 OR (args->>'date_from')::date>(args->>'date_to')::date THEN
  RAISE EXCEPTION 'invalid search bounds' USING ERRCODE='22023';
 END IF;
 IF args->>'language' IS NOT NULL AND args->>'language' NOT IN ('en','de','hu','und') THEN
  RAISE EXCEPTION 'unsupported language' USING ERRCODE='22023';
 END IF;
 IF args->>'doc_type' IS NOT NULL AND args->>'doc_type' NOT IN ('audit_report','news','procurement_notice','other') THEN
  RAISE EXCEPTION 'unsupported document type' USING ERRCODE='22023';
 END IF;
 IF vector IS NOT NULL AND vector<>'null'::jsonb THEN
  PERFORM serve._keys(vector,ARRAY['model','revision','values'],ARRAY['model','revision','values']);
  IF jsonb_typeof(vector->'values')<>'array' OR jsonb_array_length(vector->'values') NOT BETWEEN 1 AND 4096
  OR EXISTS(SELECT FROM jsonb_array_elements(vector->'values') v WHERE jsonb_typeof(v)<>'number') THEN
   RAISE EXCEPTION 'invalid search vector' USING ERRCODE='22023';
  END IF;
  query_vec:=(vector->'values')::text::public.vector; query_dimension:=public.vector_dims(query_vec);
 END IF;
 WITH eligible AS MATERIALIZED (
  SELECT ch.* FROM doc.chunk ch JOIN doc.document d ON d.id=ch.document_id
  JOIN admin.v_storage s ON s.sha256=d.artifact_sha AND s.state='present'
  WHERE reps->'chunks' @> jsonb_build_array(ch.id) AND reps->'documents' @> jsonb_build_array(d.id)
  AND d.display<>'link_only' AND d.retention<>'metadata_only'
  AND (args->>'document_id' IS NULL OR d.id=(args->>'document_id')::uuid)
  AND (args->>'language' IS NULL OR ch.language=args->>'language')
  AND (args->>'doc_type' IS NULL OR d.doc_type=CASE args->>'doc_type' WHEN 'news' THEN 'news_article' WHEN 'other' THEN 'transcription' ELSE args->>'doc_type' END)
  AND (args->>'date_from' IS NULL OR lower(d.issued_period)>=(args->>'date_from')::date)
  AND (args->>'date_to' IS NULL OR lower(d.issued_period)<=(args->>'date_to')::date)
  AND EXISTS(SELECT FROM doc.chunk_passage cp JOIN doc.passage p ON p.id=cp.passage_id
    WHERE cp.chunk_id=ch.id AND reps->'chunk_passages' @> jsonb_build_array(jsonb_build_object('chunk_id',cp.chunk_id,'passage_id',cp.passage_id))
    AND reps->'passages' @> jsonb_build_array(p.id) AND p.display<>'link_only' AND p.retention<>'metadata_only' AND p.strength<>'generated')
  AND (args->>'project_id' IS NULL OR EXISTS(
    SELECT FROM fact.assertion a JOIN review.item i ON i.subject_record_id=a.id
    JOIN review.decision dec ON dec.item_id=i.id JOIN fact.claim cl ON cl.id=a.subject_id
    JOIN doc.passage p ON p.id=cl.passage_id
    WHERE a.object_id=(args->>'project_id')::uuid AND a.predicate='about' AND p.document_id=ch.document_id
    AND reps->'records' @> jsonb_build_array(a.id) AND reps->'records' @> jsonb_build_array(cl.id)
    AND reps->'passages' @> jsonb_build_array(p.id) AND b->'decisions' @> jsonb_build_array(dec.id)
    AND dec.label='accept'))
 ), kw AS (
  SELECT id,ts_rank_cd(lex,plainto_tsquery(search_cfg,query),32) score FROM eligible
  WHERE lex @@ plainto_tsquery(search_cfg,query) ORDER BY score DESC,id LIMIT max_hits
 ), dv AS (
  SELECT ch.id,e.vec OPERATOR(public.<=>) query_vec distance FROM eligible ch JOIN doc.chunk_embedding e ON e.chunk_id=ch.id
  WHERE query_vec IS NOT NULL AND e.state='ready' AND e.model=vector->>'model' AND e.model_revision=vector->>'revision'
  AND e.dimension=query_dimension AND reps->'embeddings' @> jsonb_build_array(jsonb_build_object('chunk_id',e.chunk_id,'model',e.model,'model_revision',e.model_revision))
  ORDER BY distance,ch.id LIMIT max_hits
 ) SELECT (SELECT coalesce(jsonb_agg(id ORDER BY score DESC,id),'[]') FROM kw),
  (SELECT coalesce(jsonb_agg(id ORDER BY distance,id),'[]') FROM dv),
  (SELECT count(DISTINCT document_id) FROM eligible) INTO keyword,dense,considered;
 SELECT coalesce(jsonb_agg(id ORDER BY score DESC,id),'[]') INTO merged FROM (
 SELECT id,sum(1.0/(60+ordinal)) score FROM (
  SELECT value id,ordinal FROM jsonb_array_elements(keyword) WITH ORDINALITY a(value,ordinal)
  UNION ALL SELECT value,ordinal FROM jsonb_array_elements(dense) WITH ORDINALITY a(value,ordinal)
 ) ranks GROUP BY id ORDER BY score DESC,id LIMIT max_hits) q;
 RETURN jsonb_build_object('keyword',keyword,'vector',dense,'merged',merged,'keyword_engine','builtin',
 'documents_considered',considered,'failures',CASE WHEN vector IS NULL THEN '["QUERY_EMBEDDING_UNAVAILABLE"]'::jsonb ELSE '[]'::jsonb END);
END $$;

CREATE FUNCTION serve._result_manifest(c jsonb,p jsonb,inputs jsonb) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; item jsonb;
BEGIN
 IF p->>'evidence_manifest_sha' IS NULL THEN
  IF EXISTS(SELECT FROM serve.evidence_manifest WHERE workspace_id=(c->>'workspace_id')::uuid
   AND conversation_id=(c->>'conversation_id')::uuid AND (task_id=(c->>'task_id')::uuid OR agent_run_id=(c->>'agent_run_id')::uuid)) THEN
   RAISE EXCEPTION 'manifest digest required for this task' USING ERRCODE='42501';
  END IF;
  RETURN NULL;
 END IF;
 b:=serve._manifest(c,p->>'evidence_manifest_sha');
 IF (b->>'source_asof')::timestamptz IS DISTINCT FROM (c->>'source_asof')::timestamptz
 OR (b->>'system_asof')::timestamptz IS DISTINCT FROM (c->>'system_asof')::timestamptz THEN
  RAISE EXCEPTION 'result clocks differ from manifest' USING ERRCODE='42501';
 END IF;
 IF c->>'agent_run_id' IS NULL AND NOT EXISTS(SELECT FROM serve.derived_result r
  WHERE r.id=(p->>'refreshed_from_id')::uuid AND r.workspace_id=(c->>'workspace_id')::uuid
  AND r.conversation_id=(c->>'conversation_id')::uuid AND r.revoked_at IS NULL
  AND r.evidence_manifest_sha=p->>'evidence_manifest_sha') THEN
  RAISE EXCEPTION 'direct control must retain source manifest' USING ERRCODE='42501';
 END IF;
 FOR item IN SELECT * FROM jsonb_array_elements(inputs) LOOP
  IF NOT b#>'{representations,records}' @> jsonb_build_array((item->>'input_record_id')::uuid) THEN
   RAISE EXCEPTION 'result lineage outside task manifest' USING ERRCODE='42501';
  END IF;
  IF item->>'role'='link' AND NOT EXISTS(SELECT FROM review.decision d JOIN review.item i ON i.id=d.item_id
   WHERE d.id=(item->>'decision_id')::uuid AND i.subject_record_id=(item->>'input_record_id')::uuid
   AND d.label='accept' AND b->'decisions' @> jsonb_build_array(d.id)) THEN
   RAISE EXCEPTION 'link decision outside task manifest' USING ERRCODE='42501';
  END IF;
 END LOOP;
 IF c->>'agent_run_id' IS NOT NULL AND p->>'refreshed_from_id' IS NOT NULL AND NOT EXISTS(SELECT FROM jsonb_array_elements(b->'selected_results') s
  WHERE s->>'result_id'=p->>'refreshed_from_id') THEN
  RAISE EXCEPTION 'prior result not selected in manifest' USING ERRCODE='42501';
 END IF;
 RETURN b;
END $$;

CREATE OR REPLACE FUNCTION serve.save_result(c jsonb,p jsonb,inputs jsonb DEFAULT '[]') RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE rowdata jsonb; old serve.derived_result; rid uuid; item jsonb; outrows integer; frozen jsonb;
BEGIN
 PERFORM serve._context(c);
 frozen:=serve._result_manifest(c,p,inputs);
 PERFORM serve._keys(p,ARRAY['kind','normalised_args','as_of','source_time_basis','engine_version','catalog_refs',
  'evidence_manifest_sha','columns','status','output','output_artifact_sha','render_tables','row_count','coverage','warnings','refreshed_from_id'],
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
  IF frozen IS NULL AND item->>'role'='link' AND NOT EXISTS(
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

REVOKE ALL ON FUNCTION agent_v.manifest_rows(jsonb,text,text,uuid[]),agent_v.manifest_search(jsonb,text,jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.manifest_rows(jsonb,text,text,uuid[]) TO rail_record_reader,rail_document_reader;
GRANT EXECUTE ON FUNCTION agent_v.manifest_search(jsonb,text,jsonb,jsonb) TO rail_document_reader;
RESET ROLE;

SET ROLE view_owner;
REVOKE CREATE ON SCHEMA agent_v FROM data_owner;
RESET ROLE;
