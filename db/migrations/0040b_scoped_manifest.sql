-- SS / G16: validate only submitted identities, never collect a global corpus.
-- All helpers are private, execute as the registration owner, and take bounded
-- IDs. EP owns publication predicates; AR's project admission stays unchanged.
SET ROLE data_owner;

CREATE FUNCTION serve._manifest_difference(body jsonb, old jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb; k text; v jsonb;
BEGIN
 IF jsonb_typeof(body)='array' THEN
  SELECT coalesce(jsonb_agg(x),'[]') INTO result FROM jsonb_array_elements(body) x
  WHERE NOT coalesce(old,'[]') @> jsonb_build_array(x);
 ELSE
  result:='{}';
  FOR k,v IN SELECT * FROM jsonb_each(body) LOOP
   result:=result||jsonb_build_object(k,serve._manifest_difference(v,old->k));
  END LOOP;
 END IF;
 RETURN result;
END $$;

CREATE FUNCTION serve._manifest_occurrences(edition uuid,source_at timestamptz,system_at timestamptz)
RETURNS TABLE(fetch_id uuid,source_time timestamptz,captured_at timestamptz)
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT f.id,CASE WHEN f.id=e.first_fetch_id AND e.captured_basis<>'captured' THEN e.captured_at ELSE f.captured_at END,f.captured_at
 FROM core.edition e JOIN core.edition_capture ec ON ec.edition_id=e.id JOIN raw.fetch f ON f.id=ec.fetch_id
 WHERE e.id=edition AND f.captured_at<=system_at
 AND CASE WHEN f.id=e.first_fetch_id AND e.captured_basis<>'captured' THEN e.captured_at ELSE f.captured_at END<=source_at
 UNION ALL SELECT NULL,e.captured_at,e.captured_at FROM core.edition e
 WHERE e.id=edition AND e.first_fetch_id IS NULL AND e.captured_at<=source_at
$$;

-- A selected document's pointer is the publication authority. Do not expand
-- other documents (or every member of this document) to validate one member.
CREATE FUNCTION serve._manifest_document(document uuid,source_at timestamptz,system_at timestamptz) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT jsonb_build_object('sha',m.sha256,'families',m.body->'families')
 FROM doc.document d JOIN raw.manifest m ON m.sha256=d.generation_manifest_sha
 WHERE d.id=document AND EXISTS(SELECT FROM serve._manifest_occurrences(d.edition_id,source_at,system_at))
$$;

CREATE FUNCTION serve._manifest_member(document uuid,family text,member uuid,source_at timestamptz,system_at timestamptz) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT EXISTS(SELECT FROM raw.manifest g
 WHERE g.sha256=serve._manifest_document(document,source_at,system_at)#>>ARRAY['families',family]
 AND g.body->'members' @> jsonb_build_array(jsonb_build_object('id',member)))
$$;

CREATE FUNCTION serve._manifest_passage(passage uuid,source_at timestamptz,system_at timestamptz) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT EXISTS(SELECT FROM doc.passage p WHERE p.id=passage AND (
 serve._manifest_member(p.document_id,'passages',p.id,source_at,system_at)
 OR EXISTS(SELECT FROM raw.manifest g CROSS JOIN LATERAL jsonb_array_elements(g.body->'members') x
 JOIN doc.doc_table t ON t.id=(x->>'id')::uuid
 WHERE g.sha256=serve._manifest_document(p.document_id,source_at,system_at)#>>'{families,tables}' AND t.passage_id=p.id)))
$$;

CREATE FUNCTION serve._manifest_catalogue_identity(family text,identity_value jsonb,system_at timestamptz) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 CASE family
 WHEN 'metrics' THEN RETURN EXISTS(SELECT FROM catalog.metric m WHERE m.id=(identity_value#>>'{}')::uuid
  AND m.recorded_at<=system_at AND m.status='accepted' AND NOT EXISTS(SELECT FROM catalog.metric n
   WHERE n.metric_key=m.metric_key AND n.recorded_at<=system_at AND n.status='accepted' AND (n.recorded_at,n.version)>(m.recorded_at,m.version)));
 WHEN 'bindings' THEN RETURN EXISTS(SELECT FROM catalog.metric_binding b JOIN catalog.column_semantics s ON s.id=b.semantics_id
  WHERE b.id=(identity_value#>>'{}')::uuid AND b.recorded_at<=system_at AND b.status='accepted' AND s.status='accepted' AND s.recorded_at<=system_at
  AND serve._manifest_catalogue_identity('metrics',to_jsonb(b.metric_id),system_at)
  AND NOT EXISTS(SELECT FROM catalog.metric_binding n JOIN catalog.column_semantics ns ON ns.id=n.semantics_id
   WHERE n.binding_key=b.binding_key AND n.recorded_at<=system_at AND n.status='accepted' AND ns.status='accepted' AND ns.recorded_at<=system_at
   AND serve._manifest_catalogue_identity('metrics',to_jsonb(n.metric_id),system_at) AND (n.recorded_at,n.version)>(b.recorded_at,b.version)));
 WHEN 'semantics' THEN RETURN EXISTS(SELECT FROM catalog.metric_binding b WHERE b.semantics_id=(identity_value#>>'{}')::uuid
  AND serve._manifest_catalogue_identity('bindings',to_jsonb(b.id),system_at));
 WHEN 'policies' THEN RETURN EXISTS(SELECT FROM catalog.preference_policy p WHERE p.id=(identity_value#>>'{}')::uuid AND p.recorded_at<=system_at);
 WHEN 'rules' THEN RETURN EXISTS(SELECT FROM catalog.preference_rule r JOIN catalog.preference_policy p ON p.id=r.policy_id
  WHERE r.policy_id=(identity_value->>'policy_id')::uuid AND r.ordinal=(identity_value->>'ordinal')::integer AND p.recorded_at<=system_at
  AND identity_value=jsonb_build_object('policy_id',r.policy_id,'ordinal',r.ordinal));
 WHEN 'terms' THEN RETURN EXISTS(SELECT FROM catalog.term t WHERE t.id=(identity_value#>>'{}')::uuid AND t.status='accepted' AND t.recorded_at<=system_at);
 WHEN 'series' THEN RETURN EXISTS(SELECT FROM stats.series s WHERE s.id=(identity_value#>>'{}')::uuid AND s.created_at<=system_at);
 ELSE RETURN false;
 END CASE;
END $$;

CREATE FUNCTION serve._manifest_representation(family text,identity_value jsonb,body jsonb,source_at timestamptz,system_at timestamptz) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE reps jsonb:=body->'representations';
BEGIN
 CASE family
 WHEN 'records' THEN RETURN serve._manifest_capture((identity_value#>>'{}')::uuid,source_at,system_at) IS NOT NULL;
 WHEN 'documents' THEN RETURN serve._manifest_document((identity_value#>>'{}')::uuid,source_at,system_at) IS NOT NULL;
 WHEN 'document_manifests' THEN RETURN serve._manifest_document((identity_value->>'document_id')::uuid,source_at,system_at) IS NOT NULL
  AND identity_value=jsonb_build_object('document_id',identity_value->'document_id','sha',
  serve._manifest_document((identity_value->>'document_id')::uuid,source_at,system_at)->'sha');
 WHEN 'passages' THEN RETURN serve._manifest_passage((identity_value#>>'{}')::uuid,source_at,system_at);
 WHEN 'tables' THEN RETURN EXISTS(SELECT FROM doc.doc_table t WHERE t.id=(identity_value#>>'{}')::uuid
  AND serve._manifest_member(t.document_id,'tables',t.id,source_at,system_at));
 WHEN 'chunks' THEN RETURN EXISTS(SELECT FROM doc.chunk ch WHERE ch.id=(identity_value#>>'{}')::uuid
  AND serve._manifest_member(ch.document_id,'chunks_embeddings',ch.id,source_at,system_at));
 WHEN 'cells' THEN RETURN EXISTS(SELECT FROM doc.table_cell c JOIN doc.doc_table t ON t.id=c.table_id
  WHERE c.table_id=(identity_value->>'table_id')::uuid AND c.r=(identity_value->>'r')::integer AND c.c=(identity_value->>'c')::integer
  AND identity_value=jsonb_build_object('table_id',c.table_id,'r',c.r,'c',c.c)
  AND serve._manifest_member(t.document_id,'tables',t.id,source_at,system_at));
 WHEN 'chunk_passages' THEN RETURN EXISTS(SELECT FROM doc.chunk_passage cp JOIN doc.chunk ch ON ch.id=cp.chunk_id
  WHERE cp.chunk_id=(identity_value->>'chunk_id')::uuid AND cp.passage_id=(identity_value->>'passage_id')::uuid
  AND identity_value=jsonb_build_object('chunk_id',cp.chunk_id,'passage_id',cp.passage_id)
  AND serve._manifest_member(ch.document_id,'chunks_embeddings',ch.id,source_at,system_at));
 WHEN 'embeddings' THEN RETURN EXISTS(SELECT FROM doc.chunk ch JOIN raw.manifest g ON
  g.sha256=serve._manifest_document(ch.document_id,source_at,system_at)#>>'{families,chunks_embeddings}'
  WHERE ch.id=(identity_value->>'chunk_id')::uuid AND g.body->'embedding_keys' @> jsonb_build_array(identity_value)
  AND identity_value=jsonb_build_object('chunk_id',ch.id,'model',identity_value->'model','model_revision',identity_value->'model_revision'));
 WHEN 'pages' THEN RETURN identity_value=jsonb_build_object('reading_id',(identity_value->>'reading_id')::uuid,'page_no',(identity_value->>'page_no')::integer)
  AND (EXISTS(SELECT FROM jsonb_array_elements_text(reps->'documents') selected_id
  CROSS JOIN LATERAL jsonb_each_text(serve._manifest_document(selected_id::uuid,source_at,system_at)->'families') f
  JOIN raw.manifest g ON g.sha256=f.value WHERE g.body->'pages' @> jsonb_build_array(identity_value))
  OR EXISTS(SELECT FROM jsonb_array_elements_text(reps->'passages') selected_id JOIN doc.passage p ON p.id=selected_id::uuid
   WHERE identity_value=jsonb_build_object('reading_id',p.reading_id,'page_no',p.page_no) AND p.page_no IS NOT NULL
   AND serve._manifest_passage(p.id,source_at,system_at)));
 WHEN 'input_manifests' THEN RETURN EXISTS(SELECT FROM jsonb_array_elements_text(body->'readings') selected_id JOIN core.reading rd ON rd.id=selected_id::uuid
  WHERE rd.input_manifest_sha=identity_value#>>'{}') OR EXISTS(SELECT FROM jsonb_array_elements_text(reps->'documents') selected_id
  CROSS JOIN LATERAL jsonb_each_text(serve._manifest_document(selected_id::uuid,source_at,system_at)->'families') f
  JOIN raw.manifest g ON g.sha256=f.value WHERE g.body->'input_manifest_sha'=identity_value);
 WHEN 'evidence' THEN RETURN EXISTS(SELECT FROM jsonb_to_recordset(body->'captures') cap(record_id uuid,reading_id uuid,fetch_id uuid)
  JOIN core.record r ON r.id=cap.record_id
  LEFT JOIN stats.edition_observation m ON r.kind='observation' AND m.observation_id=r.id AND m.reading_id=cap.reading_id AND m.state='present'
  WHERE to_jsonb(CASE WHEN r.kind='observation' THEN m.evidence_id ELSE r.evidence_id END)=identity_value)
  OR EXISTS(SELECT FROM jsonb_array_elements_text(reps->'passages') selected_id JOIN doc.passage p ON p.id=selected_id::uuid WHERE to_jsonb(p.evidence_id)=identity_value)
  OR EXISTS(SELECT FROM jsonb_to_recordset(reps->'cells') x(table_id uuid,r integer,c integer)
   JOIN doc.table_cell tc ON tc.table_id=x.table_id AND tc.r=x.r AND tc.c=x.c WHERE to_jsonb(tc.evidence_id)=identity_value);
 -- New project identities are admitted exclusively by AR's project constructor.
 -- Historical selections are removed before this function is called.
 ELSE RETURN false;
 END CASE;
END $$;

-- One set-based pass over selected grains/lineages also preserves the existing
-- 8,490-row full-statistics regression within the unchanged statement deadline.
CREATE FUNCTION serve._manifest_captures(record_ids uuid[],source_at timestamptz,system_at timestamptz) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 WITH seeds AS MATERIALIZED (
 SELECT r.id,r.kind,r.lineage_key,coalesce(s.dataset_id,e.dataset_id) dataset_id,o.series_id,o.period_key
 FROM unnest(record_ids) ids JOIN core.record r ON r.id=ids
 LEFT JOIN stats.observation o ON o.id=r.id LEFT JOIN stats.series s ON s.id=o.series_id
 LEFT JOIN core.reading rd ON rd.id=r.reading_id LEFT JOIN core.edition e ON e.id=rd.edition_id
 ), eligible AS MATERIALIZED (
 SELECT rd.id,rd.published_at,rd.input_manifest_sha,e.dataset_id,e.scope,e.completeness,oc.*
 FROM (SELECT DISTINCT dataset_id FROM seeds) ds JOIN core.edition e ON e.dataset_id=ds.dataset_id
 JOIN core.reading rd ON rd.edition_id=e.id
 CROSS JOIN LATERAL serve._manifest_occurrences(e.id,source_at,system_at) oc
 WHERE rd.role='primary' AND rd.status='published' AND rd.published_at<=system_at
 AND NOT EXISTS(SELECT FROM core.reading n WHERE n.edition_id=rd.edition_id AND n.processor_key=rd.processor_key
  AND n.role='primary' AND n.status='published' AND n.published_at<=system_at AND (n.published_at,n.id)>(rd.published_at,rd.id))
 ), candidates AS (
 SELECT s.id requested_id,s.kind,e.*,m.observation_id record_id,m.state
 FROM seeds s JOIN stats.edition_observation m ON m.series_id=s.series_id AND m.period_key=s.period_key
 JOIN eligible e ON e.id=m.reading_id WHERE s.kind='observation'
 UNION ALL
 SELECT s.id,s.kind,e.*,r.id,r.state FROM seeds s JOIN core.record r ON r.kind=s.kind AND r.lineage_key=s.lineage_key
 JOIN eligible e ON e.id=r.reading_id WHERE s.kind<>'observation'
 UNION ALL
 SELECT s.id,s.kind,e.*,NULL,'absent' FROM seeds s JOIN eligible e ON e.dataset_id=s.dataset_id
 WHERE e.completeness='complete_scoped' AND (
 (s.kind='observation' AND e.scope->'series_ids' @> jsonb_build_array(s.series_id)
  AND e.scope->'period_keys' @> jsonb_build_array(s.period_key) AND NOT EXISTS(
   SELECT FROM stats.edition_observation m WHERE m.reading_id=e.id AND m.series_id=s.series_id AND m.period_key=s.period_key))
 OR (s.kind<>'observation' AND e.scope->'lineage_keys' @> jsonb_build_array(substr(s.lineage_key,38)) AND NOT EXISTS(
   SELECT FROM core.record r WHERE r.reading_id=e.id AND r.kind=s.kind AND r.lineage_key=s.lineage_key)))
 ), chosen AS (
 SELECT DISTINCT ON(requested_id) * FROM candidates
 ORDER BY requested_id,source_time DESC,captured_at DESC,fetch_id DESC NULLS LAST,published_at DESC,id DESC
 ) SELECT coalesce(jsonb_agg(jsonb_build_object('record_id',record_id,'reading_id',id,'fetch_id',fetch_id)),'[]')
 FROM chosen c WHERE c.record_id=c.requested_id AND c.state='present' AND c.input_manifest_sha IS NOT NULL
 AND (c.kind<>'claim' OR EXISTS(SELECT FROM fact.claim cl JOIN doc.passage p ON p.id=cl.passage_id
  WHERE cl.id=c.record_id AND serve._manifest_member(p.document_id,'claims',cl.id,source_at,system_at)))
 AND (c.kind<>'statement' OR NOT EXISTS(SELECT FROM fact.claim cl WHERE cl.statement_id=c.record_id)
 OR EXISTS(SELECT FROM fact.claim cl JOIN doc.passage p ON p.id=cl.passage_id WHERE cl.statement_id=c.record_id
  AND serve._manifest_member(p.document_id,'claims',cl.id,source_at,system_at)))
$$;

CREATE FUNCTION serve._manifest_capture(record uuid,source_at timestamptz,system_at timestamptz) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT x FROM jsonb_array_elements(serve._manifest_captures(ARRAY[record],source_at,system_at)) x
$$;

CREATE FUNCTION serve._manifest_selected_candidates(body jsonb,source_asof timestamptz,system_asof timestamptz,context_body jsonb DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE section text; family text; values jsonb; identity_value jsonb; accepted jsonb; result jsonb:='{}'; ok boolean;
 selected jsonb:=coalesce(context_body,body); caps jsonb; record_ids uuid[]; evidence_ids uuid[];
BEGIN
 IF octet_length(body::text)>8388608 OR serve._manifest_entries(body)>100000 THEN
  RAISE EXCEPTION 'manifest bound exceeded' USING ERRCODE='54000'; END IF;
 SELECT coalesce(array_agg(DISTINCT id),'{}') INTO record_ids FROM (
 SELECT (x->>'record_id')::uuid id FROM jsonb_array_elements(body->'captures') x
 UNION SELECT x::uuid FROM jsonb_array_elements_text(body#>'{representations,records}') x) ids;
 caps:=serve._manifest_captures(record_ids,source_asof,system_asof);
 SELECT coalesce(array_agg(DISTINCT id),'{}') INTO evidence_ids FROM (
 SELECT CASE WHEN r.kind='observation' THEN m.evidence_id ELSE r.evidence_id END id
 FROM jsonb_to_recordset(selected->'captures') cap(record_id uuid,reading_id uuid,fetch_id uuid)
 JOIN core.record r ON r.id=cap.record_id LEFT JOIN stats.edition_observation m
  ON r.kind='observation' AND m.observation_id=r.id AND m.reading_id=cap.reading_id AND m.state='present'
 UNION SELECT p.evidence_id FROM jsonb_array_elements_text(selected#>'{representations,passages}') x JOIN doc.passage p ON p.id=x::uuid
 UNION SELECT tc.evidence_id FROM jsonb_to_recordset(selected#>'{representations,cells}') x(table_id uuid,r integer,c integer)
 JOIN doc.table_cell tc ON tc.table_id=x.table_id AND tc.r=x.r AND tc.c=x.c) e WHERE id IS NOT NULL;
 FOR section,values IN SELECT * FROM jsonb_each(body) LOOP
  IF section IN ('catalogue','representations') THEN
   result:=result||jsonb_build_object(section,'{}'::jsonb);
   FOR family,values IN SELECT * FROM jsonb_each(body->section) LOOP
    IF section='representations' AND family='records' THEN
     SELECT coalesce(jsonb_agg(x),'[]') INTO accepted FROM jsonb_array_elements(values) x
     JOIN jsonb_to_recordset(caps) cap(record_id uuid) ON cap.record_id=(x#>>'{}')::uuid;
    ELSIF section='representations' AND family='evidence' THEN
     SELECT coalesce(jsonb_agg(x),'[]') INTO accepted FROM jsonb_array_elements(values) x
     JOIN unnest(evidence_ids) ev ON (x#>>'{}')::uuid=ev;
    ELSE
     SELECT coalesce(jsonb_agg(x),'[]') INTO accepted FROM jsonb_array_elements(values) x
     WHERE CASE WHEN section='catalogue' THEN serve._manifest_catalogue_identity(family,x,system_asof)
      ELSE serve._manifest_representation(family,x,selected,source_asof,system_asof) END;
    END IF;
    result:=jsonb_set(result,ARRAY[section,family],accepted);
   END LOOP;
  ELSE
   IF section='captures' THEN
    SELECT coalesce(jsonb_agg(x),'[]') INTO accepted FROM jsonb_array_elements(values) x
    JOIN jsonb_array_elements(caps) cap ON x=cap;
    result:=result||jsonb_build_object(section,accepted);
    CONTINUE;
   END IF;
   accepted:='[]';
   FOR identity_value IN SELECT * FROM jsonb_array_elements(values) LOOP
    IF section='captures' THEN ok:=identity_value=serve._manifest_capture((identity_value->>'record_id')::uuid,source_asof,system_asof);
    ELSIF section='readings' THEN
     ok:=EXISTS(SELECT FROM core.reading rd WHERE rd.id=(identity_value#>>'{}')::uuid AND rd.status='published' AND rd.published_at<=system_asof
      AND rd.input_manifest_sha IS NOT NULL AND (
       EXISTS(SELECT FROM jsonb_array_elements(selected->'captures') cap WHERE cap->'reading_id'=identity_value)
       OR EXISTS(SELECT FROM jsonb_array_elements_text(selected#>'{representations,passages}') selected_id JOIN doc.passage p ON p.id=selected_id::uuid WHERE to_jsonb(p.reading_id)=identity_value)
       OR EXISTS(SELECT FROM jsonb_array_elements_text(selected#>'{representations,tables}') selected_id JOIN doc.doc_table t ON t.id=selected_id::uuid WHERE to_jsonb(t.reading_id)=identity_value)
       OR EXISTS(SELECT FROM jsonb_array_elements_text(selected#>'{representations,chunks}') selected_id JOIN doc.chunk ch ON ch.id=selected_id::uuid WHERE to_jsonb(ch.reading_id)=identity_value)
       OR EXISTS(SELECT FROM jsonb_array_elements(selected#>'{representations,pages}') p WHERE p->'reading_id'=identity_value)));
    ELSIF section='decisions' THEN
     ok:=EXISTS(SELECT FROM review.decision d JOIN review.item i ON i.id=d.item_id JOIN fact.assertion a ON a.id=i.subject_record_id
      WHERE d.id=(identity_value#>>'{}')::uuid AND d.decided_at<=system_asof AND serve._manifest_capture(a.id,source_asof,system_asof) IS NOT NULL
      AND d.id=(SELECT dd.id FROM review.item ii JOIN review.decision dd ON dd.item_id=ii.id WHERE ii.subject_record_id=a.id
       AND dd.decided_at<=system_asof ORDER BY dd.decided_at DESC,dd.id DESC LIMIT 1));
    ELSE ok:=false;
    END IF;
    IF ok THEN accepted:=accepted||jsonb_build_array(identity_value); END IF;
   END LOOP;
   result:=result||jsonb_build_object(section,accepted);
  END IF;
 END LOOP;
 RETURN result;
END $$;

CREATE OR REPLACE FUNCTION serve._manifest_closure(body jsonb) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE reps jsonb:=body->'representations';
BEGIN
 IF EXISTS(SELECT FROM jsonb_to_recordset(body->'captures') x(reading_id uuid,record_id uuid)
  WHERE NOT EXISTS(SELECT FROM jsonb_array_elements_text(body->'readings') rd WHERE rd::uuid=x.reading_id)
  OR NOT EXISTS(SELECT FROM jsonb_array_elements_text(reps->'records') rec WHERE rec::uuid=x.record_id)) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
 IF jsonb_array_length(coalesce(reps->'records','[]'))>0 THEN
 IF EXISTS(SELECT FROM jsonb_array_elements(reps->'records') x WHERE NOT EXISTS(
  SELECT FROM jsonb_array_elements(body->'captures') cap WHERE cap->'record_id'=x) AND NOT EXISTS(
  SELECT FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id JOIN fact.assertion a ON a.id=r.id
  WHERE r.id=(x#>>'{}')::uuid AND rd.role='inference' AND rd.edition_id IS NULL
  AND reps->'records' @> jsonb_build_array(a.subject_id) AND reps->'records' @> jsonb_build_array(a.object_id)
  AND EXISTS(SELECT FROM fact.assertion_evidence ae WHERE ae.assertion_id=a.id AND reps->'evidence' @> jsonb_build_array(ae.evidence_id)))) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
 END IF;
 IF jsonb_array_length(coalesce(reps->'passages','[]'))>0 THEN
 IF EXISTS(SELECT FROM jsonb_array_elements_text(reps->'passages') ids JOIN doc.passage p ON p.id=ids::uuid WHERE true
  AND (NOT body->'readings' @> jsonb_build_array(p.reading_id) OR NOT reps->'documents' @> jsonb_build_array(p.document_id)
   OR NOT reps->'evidence' @> jsonb_build_array(p.evidence_id)
   OR (p.page_no IS NOT NULL AND NOT reps->'pages' @> jsonb_build_array(jsonb_build_object('reading_id',p.reading_id,'page_no',p.page_no))))) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
 END IF;
 IF jsonb_array_length(coalesce(reps->'documents','[]'))>0 THEN
 IF EXISTS(SELECT FROM jsonb_array_elements_text(reps->'documents') ids JOIN doc.document d ON d.id=ids::uuid WHERE true
  AND NOT EXISTS(SELECT FROM jsonb_array_elements_text(body->'readings') ids JOIN core.reading rd ON rd.id=ids::uuid WHERE rd.edition_id=d.edition_id)) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
 END IF;
 IF jsonb_array_length(coalesce(reps->'chunks','[]'))>0 THEN
 IF EXISTS(SELECT FROM jsonb_array_elements_text(reps->'chunks') ids JOIN doc.chunk ch ON ch.id=ids::uuid WHERE true
  AND (NOT body->'readings' @> jsonb_build_array(ch.reading_id) OR NOT reps->'documents' @> jsonb_build_array(ch.document_id))) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
 END IF;
 IF jsonb_array_length(coalesce(reps->'tables','[]'))>0 THEN
 IF EXISTS(SELECT FROM jsonb_array_elements_text(reps->'tables') ids JOIN doc.doc_table t ON t.id=ids::uuid WHERE true
  AND (NOT body->'readings' @> jsonb_build_array(t.reading_id) OR NOT reps->'documents' @> jsonb_build_array(t.document_id))) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
 END IF;
 IF EXISTS(SELECT FROM jsonb_to_recordset(body->'captures') cap(record_id uuid,reading_id uuid,fetch_id uuid)
  JOIN core.record r ON r.id=cap.record_id LEFT JOIN stats.edition_observation m ON r.kind='observation'
   AND m.observation_id=r.id AND m.reading_id=cap.reading_id AND m.state='present'
  WHERE NOT EXISTS(SELECT FROM jsonb_array_elements_text(reps->'evidence') ev
   WHERE ev::uuid=CASE WHEN r.kind='observation' THEN m.evidence_id ELSE r.evidence_id END)) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
 IF jsonb_array_length(coalesce(reps->'cells','[]'))>0 THEN
 IF EXISTS(SELECT FROM jsonb_array_elements(reps->'cells') x WHERE NOT reps->'tables' @> jsonb_build_array(x->'table_id')) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
 END IF;
 IF jsonb_array_length(coalesce(reps->'embeddings','[]'))>0 THEN
 IF EXISTS(SELECT FROM jsonb_array_elements(reps->'embeddings') x WHERE NOT reps->'chunks' @> jsonb_build_array(x->'chunk_id')) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
 END IF;
 IF jsonb_array_length(coalesce(reps->'chunk_passages','[]'))>0 THEN
 IF EXISTS(SELECT FROM jsonb_array_elements(reps->'chunk_passages') x WHERE NOT reps->'chunks' @> jsonb_build_array(x->'chunk_id')
   OR NOT reps->'passages' @> jsonb_build_array(x->'passage_id')) THEN
  RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514';
 END IF;
 END IF;
END $$;

CREATE OR REPLACE FUNCTION serve.register_manifest(c jsonb,body jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE candidate jsonb; allowed jsonb:='{}'; family text; k text; v jsonb; prior serve.evidence_manifest;
 pending jsonb; identities jsonb; document_id uuid; publication jsonb; digest text; selection jsonb;
 result serve.derived_result; previous jsonb; widget serve.widget_version; continuation record;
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
  previous:=serve._merge_manifest(serve._manifest_difference(body-'version'-'source_asof'-'system_asof'-'selected_results',
   body-'version'-'source_asof'-'system_asof'-'selected_results'),previous-'version'-'source_asof'-'system_asof'-'selected_results');
  PERFORM serve._manifest_subset(previous-'version'-'source_asof'-'system_asof'-'selected_results',
   body-'version'-'source_asof'-'system_asof'-'selected_results');
  allowed:=serve._merge_manifest(allowed,previous-'version'-'source_asof'-'system_asof'-'selected_results');
 END LOOP;
 identities:=body-'version'-'source_asof'-'system_asof'-'selected_results';
 -- Preserve duplicate and shape refusal before removing historical identities.
 PERFORM serve._manifest_subset(identities,identities);
 PERFORM serve._keys(identities->'catalogue',ARRAY['metrics','bindings','semantics','policies','rules','terms','series'],ARRAY[]::text[]);
 PERFORM serve._keys(identities->'representations',ARRAY['records','evidence','documents','passages','pages','tables','cells','chunks','chunk_passages','embeddings','document_manifests','input_manifests','project_roots','project_links'],ARRAY[]::text[]);
 pending:=serve._manifest_difference(identities,allowed);
 candidate:=serve._manifest_selected_candidates(pending,(body->>'source_asof')::timestamptz,(body->>'system_asof')::timestamptz,identities);
 PERFORM serve._manifest_subset(pending,candidate);
 -- Fresh readings require their registered inputs; authorized historical rows
 -- retain their old closure even when they predate the publication registry.
 IF EXISTS(SELECT FROM jsonb_array_elements_text(pending->'readings') selected_id JOIN core.reading rd ON rd.id=selected_id::uuid
  WHERE NOT coalesce(body#>'{representations,input_manifests}','[]') @> jsonb_build_array(rd.input_manifest_sha)) THEN
  RAISE EXCEPTION 'reading input closure missing' USING ERRCODE='23514'; END IF;
 -- Check only documents reached by NEW submitted members. Historical selected
 -- generations keep their original proofs, even after the active pointer moves.
 FOR document_id IN
  SELECT x::uuid FROM jsonb_array_elements_text(pending#>'{representations,documents}') x
  UNION SELECT (x->>'document_id')::uuid FROM jsonb_array_elements(pending#>'{representations,document_manifests}') x
  UNION SELECT p.document_id FROM jsonb_array_elements_text(pending#>'{representations,passages}') x JOIN doc.passage p ON p.id=x::uuid
  UNION SELECT t.document_id FROM jsonb_array_elements_text(pending#>'{representations,tables}') x JOIN doc.doc_table t ON t.id=x::uuid
  UNION SELECT ch.document_id FROM jsonb_array_elements_text(pending#>'{representations,chunks}') x JOIN doc.chunk ch ON ch.id=x::uuid
  UNION SELECT d.id FROM jsonb_array_elements(pending#>'{representations,pages}') x
   JOIN core.reading rd ON rd.id=(x->>'reading_id')::uuid JOIN doc.document d ON d.edition_id=rd.edition_id
  UNION SELECT t.document_id FROM jsonb_array_elements(pending#>'{representations,cells}') x JOIN doc.doc_table t ON t.id=(x->>'table_id')::uuid
  UNION SELECT ch.document_id FROM jsonb_array_elements(pending#>'{representations,embeddings}') x JOIN doc.chunk ch ON ch.id=(x->>'chunk_id')::uuid
  UNION SELECT ch.document_id FROM jsonb_array_elements(pending#>'{representations,chunk_passages}') x JOIN doc.chunk ch ON ch.id=(x->>'chunk_id')::uuid
 LOOP
  publication:=serve._manifest_document(document_id,(body->>'source_asof')::timestamptz,(body->>'system_asof')::timestamptz);
  IF NOT coalesce(body#>'{representations,document_manifests}','[]') @>
   jsonb_build_array(jsonb_build_object('document_id',document_id,'sha',publication->'sha'))
  OR EXISTS(SELECT FROM jsonb_each_text(publication->'families') f JOIN raw.manifest g ON g.sha256=f.value
   WHERE NOT coalesce(register_manifest.body#>'{representations,input_manifests}','[]') @> jsonb_build_array(g.body->'input_manifest_sha')) THEN
   RAISE EXCEPTION 'document publication/input closure missing' USING ERRCODE='23514';
  END IF;
 END LOOP;
 PERFORM serve._manifest_closure(body);
 INSERT INTO serve.evidence_manifest VALUES((c->>'workspace_id')::uuid,(c->>'conversation_id')::uuid,
  (c->>'task_id')::uuid,(c->>'agent_run_id')::uuid,digest,body);
 RETURN digest;
END $$;

REVOKE ALL ON FUNCTION serve._manifest_difference(jsonb,jsonb),
 serve._manifest_occurrences(uuid,timestamptz,timestamptz),serve._manifest_document(uuid,timestamptz,timestamptz),
 serve._manifest_member(uuid,text,uuid,timestamptz,timestamptz),serve._manifest_passage(uuid,timestamptz,timestamptz),
 serve._manifest_capture(uuid,timestamptz,timestamptz),serve._manifest_catalogue_identity(text,jsonb,timestamptz),
 serve._manifest_representation(text,jsonb,jsonb,timestamptz,timestamptz),
 serve._manifest_captures(uuid[],timestamptz,timestamptz),
 serve._manifest_selected_candidates(jsonb,timestamptz,timestamptz,jsonb) FROM PUBLIC;
RESET ROLE;
