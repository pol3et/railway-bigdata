-- AR: frozen search and result lineage accept actual confirmed about/yes labels.
SET ROLE view_owner;
GRANT CREATE ON SCHEMA agent_v TO data_owner;
SET ROLE data_owner;
CREATE OR REPLACE FUNCTION serve._result_manifest(c jsonb,p jsonb,inputs jsonb) RETURNS jsonb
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
 -- Hashable set difference replaces one linear JSON containment scan per row.
 -- Cast through uuid exactly as before; duplicates remain valid lineage rows.
 IF EXISTS(
  SELECT jsonb_build_array((i->>'input_record_id')::uuid)->0 FROM jsonb_array_elements(inputs) i
  EXCEPT SELECT value FROM jsonb_array_elements(b#>'{representations,records}')
 ) THEN RAISE EXCEPTION 'result lineage outside task manifest' USING ERRCODE='42501'; END IF;
 FOR item IN SELECT * FROM jsonb_array_elements(inputs) i WHERE i->>'role'='link' LOOP
  IF item->>'role'='link' AND NOT EXISTS(SELECT FROM review.decision d JOIN review.item i ON i.id=d.item_id
   WHERE d.id=(item->>'decision_id')::uuid AND i.subject_record_id=(item->>'input_record_id')::uuid
   AND review.project_decision_accepted(d.id) AND b->'decisions' @> jsonb_build_array(d.id)) THEN
   RAISE EXCEPTION 'link decision outside task manifest' USING ERRCODE='42501';
  END IF;
 END LOOP;
 IF c->>'agent_run_id' IS NOT NULL AND p->>'refreshed_from_id' IS NOT NULL AND NOT EXISTS(SELECT FROM jsonb_array_elements(b->'selected_results') s
  WHERE s->>'result_id'=p->>'refreshed_from_id') THEN
  RAISE EXCEPTION 'prior result not selected in manifest' USING ERRCODE='42501';
 END IF;
 RETURN b;
END $$;

CREATE OR REPLACE FUNCTION agent_v.manifest_search(c jsonb,sha text,args jsonb,vector jsonb DEFAULT NULL) RETURNS jsonb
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
    AND review.project_decision_accepted(dec.id)))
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

RESET ROLE;
SET ROLE view_owner;
REVOKE CREATE ON SCHEMA agent_v FROM data_owner;
RESET ROLE;
