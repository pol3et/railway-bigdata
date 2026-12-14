-- Bound document-family validation and selected snapshot work at demo scale.
SET ROLE data_owner;
-- Strict recursive JSONPath visits every array once, including a root array.
-- Count the same entries without a PL/pgSQL call for every scalar leaf.
CREATE OR REPLACE FUNCTION serve._manifest_entries(val jsonb) RETURNS bigint
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce(sum((n#>>'{}')::bigint),0)::bigint
 FROM jsonb_path_query(val,'strict $.** ? (@.type() == "array").size()') n
$$;

-- JSONB already canonicalizes object keys. A subtree without arrays cannot
-- change during normalization. Arrays still sort by normalized element text.
CREATE OR REPLACE FUNCTION serve._canonical_manifest(val jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE result jsonb;
BEGIN
 -- A normalized tree is a fixed point. Checking adjacent array values
 -- avoids rebuilding multi-megabyte objects when candidate fragments were
 -- already canonicalized. Every nested array is checked in strict mode.
 IF NOT EXISTS(
  SELECT FROM jsonb_path_query(val,'strict $.** ? (@.type() == "array")') a
  CROSS JOIN LATERAL (
   SELECT x::text value,lag(x::text) OVER (ORDER BY n) previous
   FROM jsonb_array_elements(a) WITH ORDINALITY e(x,n)
  ) ordered WHERE previous>value
 ) THEN RETURN val; END IF;
 IF jsonb_typeof(val)='array' THEN
  SELECT coalesce(jsonb_agg(v ORDER BY v::text),'[]') INTO result FROM
   (SELECT CASE WHEN jsonb_typeof(x)='array' OR (jsonb_typeof(x)='object' AND jsonb_path_exists(x,'strict $.** ? (@.type() == "array")')) THEN serve._canonical_manifest(x) ELSE x END v
    FROM jsonb_array_elements(val) x) q;
 ELSIF jsonb_typeof(val)='object' THEN
  SELECT coalesce(jsonb_object_agg(k,CASE WHEN jsonb_typeof(v) IN ('array','object') THEN serve._canonical_manifest(v) ELSE v END),'{}')
   INTO result FROM jsonb_each(val) e(k,v);
 ELSE result:=val; END IF;
 RETURN result;
END $$;

-- Keep every generation predicate, but carry only member IDs through joins.
-- In particular a chunk/passage dependency check must not retain one copy of
-- a toasted generation body per link in a materialize/hash plan.
CREATE OR REPLACE FUNCTION doc.validate_generation(document_id uuid,family text,sha text) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; d doc.document; src uuid; expected_kind text; members jsonb; selected_pages jsonb; deps jsonb; bad boolean;
BEGIN
 SELECT * INTO STRICT d FROM doc.document WHERE id=document_id;
 SELECT ds.source_id INTO src FROM core.edition e JOIN core.dataset ds ON ds.id=e.dataset_id WHERE e.id=d.edition_id;
 SELECT m.body INTO b FROM raw.manifest m JOIN raw.artifact a ON a.sha256=m.sha256
 WHERE m.sha256=sha AND m.kind='document_generation' AND a.source_id=src;
 IF b IS NULL OR b->>'document_id' IS DISTINCT FROM document_id::text OR b->>'family' IS DISTINCT FROM family THEN
  RAISE EXCEPTION 'Invalid document generation identity' USING ERRCODE='23514'; END IF;
 members:=b->'members'; selected_pages:=b->'pages'; deps:=b->'depends_on';
 expected_kind:=CASE family WHEN 'passages' THEN 'passage' WHEN 'tables' THEN 'table' WHEN 'chunks_embeddings' THEN 'chunk' ELSE 'claim' END;
 IF EXISTS(SELECT FROM jsonb_array_elements(members) x GROUP BY x->>'id' HAVING count(*)>1)
 OR EXISTS(SELECT FROM jsonb_array_elements(selected_pages) x GROUP BY x->>'page_no' HAVING count(*)>1) THEN
  RAISE EXCEPTION 'Duplicate generation identity'; END IF;
 PERFORM raw._manifest_keys(x,ARRAY['page_no','reading_id']) FROM jsonb_array_elements(selected_pages) x;
 IF EXISTS(SELECT FROM jsonb_to_recordset(selected_pages) x(page_no integer,reading_id uuid)
  LEFT JOIN doc.page p ON p.reading_id=x.reading_id AND p.page_no=x.page_no LEFT JOIN core.reading rd ON rd.id=p.reading_id
  WHERE rd.id IS NULL OR rd.role<>'primary' OR rd.status<>'published' OR rd.input_manifest_sha IS NULL OR rd.edition_id<>d.edition_id) THEN
  RAISE EXCEPTION 'Invalid generation page' USING ERRCODE='23514'; END IF;
 PERFORM raw._manifest_keys(x,ARRAY['kind','id']) FROM jsonb_array_elements(members) x;
 IF EXISTS(SELECT FROM jsonb_array_elements(members) x WHERE x->>'kind' IS DISTINCT FROM expected_kind) THEN
  RAISE EXCEPTION 'Wrong generation member kind'; END IF;
 WITH ids AS MATERIALIZED (SELECT id FROM jsonb_to_recordset(members) x(id uuid)),
 resolved AS MATERIALIZED (
  SELECT p.document_id,p.reading_id,p.page_no,NULL::integer[] table_pages FROM ids x LEFT JOIN doc.passage p ON p.id=x.id WHERE family='passages'
  UNION ALL SELECT t.document_id,t.reading_id,NULL,t.pages FROM ids x LEFT JOIN doc.doc_table t ON t.id=x.id WHERE family='tables'
  UNION ALL SELECT c.document_id,c.reading_id,NULL,NULL::integer[] FROM ids x LEFT JOIN doc.chunk c ON c.id=x.id WHERE family='chunks_embeddings'
  UNION ALL SELECT p.document_id,r.reading_id,NULL,NULL::integer[] FROM ids x LEFT JOIN fact.claim c ON c.id=x.id
   LEFT JOIN core.record r ON r.id=c.id LEFT JOIN doc.passage p ON p.id=c.passage_id WHERE family NOT IN ('passages','tables','chunks_embeddings')
 ) SELECT EXISTS(SELECT FROM resolved m LEFT JOIN core.reading rd ON rd.id=m.reading_id
   WHERE m.document_id IS DISTINCT FROM validate_generation.document_id OR rd.id IS NULL OR rd.status<>'published'
    OR rd.role<>'primary' OR rd.input_manifest_sha IS NULL OR rd.edition_id<>d.edition_id) INTO bad;
 IF bad THEN RAISE EXCEPTION 'Invalid generation member or reading status' USING ERRCODE='23514'; END IF;
 IF family='passages' AND EXISTS(
  SELECT jsonb_build_object('page_no',p.page_no,'reading_id',p.reading_id)
  FROM jsonb_to_recordset(members) x(id uuid) JOIN doc.passage p ON p.id=x.id WHERE p.page_no IS NOT NULL
  EXCEPT SELECT pg FROM jsonb_array_elements(selected_pages) pg) THEN
  RAISE EXCEPTION 'Generation member page missing' USING ERRCODE='23514'; END IF;
 IF family='tables' AND EXISTS(
  SELECT jsonb_build_object('page_no',n,'reading_id',t.reading_id)
  FROM jsonb_to_recordset(members) x(id uuid) JOIN doc.doc_table t ON t.id=x.id CROSS JOIN LATERAL unnest(t.pages) n
  EXCEPT SELECT pg FROM jsonb_array_elements(selected_pages) pg) THEN
  RAISE EXCEPTION 'Split multipage table' USING ERRCODE='23514'; END IF;
 IF family='chunks_embeddings' THEN
  -- Ownership can be shared by an embedding retry, but its document,
  -- dependencies and exact immutable chunk membership must still agree.
  WITH chunks AS MATERIALIZED (SELECT c.id,c.generation_sha FROM jsonb_to_recordset(members) x(id uuid) JOIN doc.chunk c ON c.id=x.id),
  owners AS MATERIALIZED (
   SELECT own.sha256 FROM (SELECT DISTINCT generation_sha FROM chunks) s JOIN raw.manifest own ON own.sha256=s.generation_sha
   WHERE own.kind='document_generation' AND own.body->>'document_id'=validate_generation.document_id::text AND own.body->'depends_on'=deps
  ), owned_members AS MATERIALIZED (
   SELECT own.sha256,x->>'id' id,x->>'kind' kind FROM owners o JOIN raw.manifest own ON own.sha256=o.sha256 CROSS JOIN LATERAL jsonb_array_elements(own.body->'members') x
  ) SELECT EXISTS(SELECT generation_sha,id::text FROM chunks
   EXCEPT SELECT sha256,id FROM owned_members WHERE kind='chunk') INTO bad;
  IF bad THEN RAISE EXCEPTION 'Invalid generation member or reading status' USING ERRCODE='23514'; END IF;
  IF EXISTS(SELECT FROM jsonb_array_elements(b->'embedding_keys') x WHERE NOT members @> jsonb_build_array(jsonb_build_object('kind','chunk','id',x->'chunk_id'))
   OR NOT EXISTS(SELECT FROM doc.chunk_embedding e WHERE e.chunk_id=(x->>'chunk_id')::uuid AND e.model=x->>'model'
    AND e.model_revision=x->>'model_revision' AND e.state='ready')) THEN RAISE EXCEPTION 'Invalid generation embedding'; END IF;
  WITH selected_chunks AS MATERIALIZED (SELECT id FROM jsonb_to_recordset(members) x(id uuid)),
  passage_members AS MATERIALIZED (
   SELECT x->>'id' id FROM raw.manifest m CROSS JOIN LATERAL jsonb_array_elements(m.body->'members') x
   WHERE m.sha256=deps->>'passages' AND x @> jsonb_build_object('kind','passage')
  ), table_passages AS MATERIALIZED (
   SELECT t.passage_id id FROM raw.manifest m CROSS JOIN LATERAL jsonb_array_elements(m.body->'members') x
   JOIN doc.doc_table t ON t.id=(x->>'id')::uuid WHERE m.sha256=deps->>'tables'
  ) SELECT EXISTS(SELECT cp.passage_id::text FROM selected_chunks x JOIN doc.chunk_passage cp ON cp.chunk_id=x.id
   EXCEPT (SELECT id FROM passage_members UNION SELECT id::text FROM table_passages)) INTO bad;
  IF bad THEN RAISE EXCEPTION 'Chunk has incompatible passage dependency'; END IF;
 ELSIF family='claims' THEN
  WITH passage_members AS MATERIALIZED (
   SELECT x->>'id' id FROM raw.manifest m CROSS JOIN LATERAL jsonb_array_elements(m.body->'members') x
   WHERE m.sha256=deps->>'passages' AND x @> jsonb_build_object('kind','passage')
  ) SELECT EXISTS(SELECT c.passage_id::text FROM jsonb_to_recordset(members) x(id uuid) JOIN fact.claim c ON c.id=x.id
   EXCEPT SELECT id FROM passage_members) INTO bad;
  IF bad THEN RAISE EXCEPTION 'Claim has incompatible passage dependency'; END IF;
 ELSIF b->'embedding_keys'<>'[]'::jsonb THEN RAISE EXCEPTION 'Embeddings require chunks family'; END IF;
END $$;

-- Expand only documents reached by submitted identities. Materialize publication
-- and generation membership once, rather than re-reading a large JSON value for
-- every passage, page and link. All predicates match the scalar validators.
CREATE FUNCTION serve._manifest_document_candidates(body jsonb,selected jsonb,source_at timestamptz,system_at timestamptz) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp SET jit=off AS $$
 WITH requested AS MATERIALIZED (
  SELECT key family,value FROM jsonb_each(body->'representations')
  WHERE key IN ('documents','document_manifests','passages','tables','chunks','cells','chunk_passages','embeddings','pages','input_manifests')
 ), ids AS MATERIALIZED (
  SELECT family,x value,CASE WHEN family IN ('documents','passages','tables','chunks') THEN to_jsonb((x#>>'{}')::uuid)
   WHEN family='document_manifests' THEN x||jsonb_build_object('document_id',(x->>'document_id')::uuid) ELSE x END identity
  FROM requested CROSS JOIN LATERAL jsonb_array_elements(value) x
 ), seeds AS (
  SELECT value::uuid document_id FROM jsonb_array_elements_text(selected#>'{representations,documents}')
  UNION SELECT (value#>>'{}')::uuid FROM ids WHERE family='documents'
  UNION SELECT (value->>'document_id')::uuid FROM ids WHERE family='document_manifests'
  UNION SELECT p.document_id FROM ids JOIN doc.passage p ON p.id=(value#>>'{}')::uuid WHERE family='passages'
  UNION SELECT t.document_id FROM ids JOIN doc.doc_table t ON t.id=(value#>>'{}')::uuid WHERE family='tables'
  UNION SELECT ch.document_id FROM ids JOIN doc.chunk ch ON ch.id=(value#>>'{}')::uuid WHERE family='chunks'
  UNION SELECT t.document_id FROM ids JOIN doc.doc_table t ON t.id=(value->>'table_id')::uuid WHERE family='cells'
  UNION SELECT ch.document_id FROM ids JOIN doc.chunk ch ON ch.id=(value->>'chunk_id')::uuid WHERE family IN ('chunk_passages','embeddings')
  UNION SELECT p.document_id FROM jsonb_array_elements_text(selected#>'{representations,passages}') x JOIN doc.passage p ON p.id=x::uuid
 ), publications AS MATERIALIZED (
  SELECT d.id,m.sha256,m.body->'families' families FROM seeds s JOIN doc.document d ON d.id=s.document_id
  JOIN raw.manifest m ON m.sha256=d.generation_manifest_sha
  WHERE EXISTS(SELECT FROM serve._manifest_occurrences(d.edition_id,source_at,system_at))
 ), generations AS MATERIALIZED (
  SELECT p.id document_id,f.key family,g.body FROM publications p
  CROSS JOIN LATERAL jsonb_each_text(p.families) f JOIN raw.manifest g ON g.sha256=f.value
 ), members AS MATERIALIZED (
  SELECT g.document_id,g.family,x->>'id' id,(x->>'id')::uuid member_id FROM generations g CROSS JOIN LATERAL jsonb_array_elements(g.body->'members') x
 ), live_tables AS MATERIALIZED (
  SELECT t.id,t.document_id,t.passage_id FROM members m JOIN doc.doc_table t ON t.id=m.member_id
  WHERE m.family='tables' AND m.document_id=t.document_id AND m.id=t.id::text
 ), live_chunks AS MATERIALIZED (
  SELECT ch.id,ch.document_id FROM members m JOIN doc.chunk ch ON ch.id=m.member_id
  WHERE m.family='chunks_embeddings' AND m.document_id=ch.document_id AND m.id=ch.id::text
 ), live_passages AS MATERIALIZED (
  SELECT p.id,p.document_id,p.reading_id,p.page_no FROM members m JOIN doc.passage p ON p.id=m.member_id
  WHERE m.family='passages' AND m.document_id=p.document_id AND m.id=p.id::text
  UNION SELECT p.id,p.document_id,p.reading_id,p.page_no FROM members m JOIN doc.doc_table t ON t.id=m.member_id
   JOIN doc.passage p ON p.id=t.passage_id WHERE m.family='tables' AND m.document_id=p.document_id
 ), eligible AS (
  SELECT 'documents' family,to_jsonb(p.id) value FROM publications p
  UNION ALL SELECT 'document_manifests',jsonb_build_object('document_id',p.id,'sha',p.sha256) FROM publications p
  UNION ALL SELECT 'passages',to_jsonb(p.id) FROM live_passages p
  UNION ALL SELECT 'tables',to_jsonb(t.id) FROM live_tables t
  UNION ALL SELECT 'chunks',to_jsonb(ch.id) FROM live_chunks ch
  UNION ALL SELECT 'cells',jsonb_build_object('table_id',c.table_id,'r',c.r,'c',c.c)
   FROM live_tables t JOIN doc.table_cell c ON c.table_id=t.id
  UNION ALL SELECT 'chunk_passages',jsonb_build_object('chunk_id',cp.chunk_id,'passage_id',cp.passage_id)
   FROM live_chunks ch JOIN doc.chunk_passage cp ON cp.chunk_id=ch.id
  UNION ALL SELECT 'embeddings',x FROM generations g CROSS JOIN LATERAL jsonb_array_elements(g.body->'embedding_keys') x
   JOIN doc.chunk ch ON ch.id=(x->>'chunk_id')::uuid AND ch.document_id=g.document_id
   WHERE g.family='chunks_embeddings' AND x=jsonb_build_object('chunk_id',ch.id,'model',x->'model','model_revision',x->'model_revision')
  UNION ALL SELECT 'pages',pg FROM generations g JOIN jsonb_array_elements_text(selected#>'{representations,documents}') d ON d::uuid=g.document_id
   CROSS JOIN LATERAL jsonb_array_elements(g.body->'pages') pg
   WHERE pg=jsonb_build_object('reading_id',(pg->>'reading_id')::uuid,'page_no',(pg->>'page_no')::integer)
  UNION ALL SELECT 'pages',jsonb_build_object('reading_id',p.reading_id,'page_no',p.page_no)
   FROM jsonb_array_elements_text(selected#>'{representations,passages}') x JOIN live_passages p ON p.id=x::uuid WHERE p.page_no IS NOT NULL
  UNION ALL SELECT 'input_manifests',to_jsonb(rd.input_manifest_sha)
   FROM jsonb_array_elements_text(selected->'readings') x JOIN core.reading rd ON rd.id=x::uuid
  UNION ALL SELECT 'input_manifests',g.body->'input_manifest_sha'
   FROM generations g JOIN jsonb_array_elements_text(selected#>'{representations,documents}') d ON d::uuid=g.document_id
 ), accepted AS (
  SELECT i.family,i.value FROM ids i JOIN (SELECT DISTINCT family,value FROM eligible) e
   ON e.family=i.family AND e.value=i.identity
 ), grouped AS (SELECT family,jsonb_agg(value) values FROM accepted GROUP BY family)
 SELECT coalesce(jsonb_object_agg(r.family,coalesce(g.values,'[]')),'{}') FROM requested r LEFT JOIN grouped g USING(family)
$$;
REVOKE ALL ON FUNCTION serve._manifest_document_candidates(jsonb,jsonb,timestamptz,timestamptz) FROM PUBLIC;

CREATE OR REPLACE FUNCTION serve._manifest_selected_candidates(body jsonb,source_asof timestamptz,system_asof timestamptz,context_body jsonb DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE section text; family text; values jsonb; identity_value jsonb; accepted jsonb; result jsonb:='{}'; ok boolean;
 selected jsonb:=coalesce(context_body,body); caps jsonb; record_ids uuid[]; evidence_ids uuid[]; document_candidates jsonb;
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
 document_candidates:=serve._manifest_document_candidates(body,selected,source_asof,system_asof);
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
    ELSIF section='representations' AND document_candidates ? family THEN
     accepted:=document_candidates->family;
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
 IF jsonb_array_length(coalesce(reps->'documents','[]'))>0 THEN
 IF EXISTS(SELECT FROM jsonb_array_elements_text(reps->'documents') ids JOIN doc.document d ON d.id=ids::uuid WHERE true
  AND NOT EXISTS(SELECT FROM jsonb_array_elements_text(body->'readings') ids JOIN core.reading rd ON rd.id=ids::uuid WHERE rd.edition_id=d.edition_id)) THEN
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
 -- Check the same exact JSON identities as the containment predicates, once
 -- per submitted family. EXCEPT hashes small identity rows rather than doing
 -- one full evidence/page-array scan for every passage or chunk link.
 IF jsonb_array_length(coalesce(reps->'passages','[]'))+
    jsonb_array_length(coalesce(reps->'chunks','[]'))+
    jsonb_array_length(coalesce(reps->'tables','[]'))+
    jsonb_array_length(coalesce(reps->'cells','[]'))+
    jsonb_array_length(coalesce(reps->'embeddings','[]'))+
    jsonb_array_length(coalesce(reps->'chunk_passages','[]'))>0 THEN
  IF EXISTS(
   WITH needed AS (
    SELECT x.family,x.value FROM jsonb_array_elements_text(reps->'passages') ids JOIN doc.passage p ON p.id=ids::uuid
    CROSS JOIN LATERAL (VALUES ('readings',to_jsonb(p.reading_id)),('documents',to_jsonb(p.document_id)),
     ('evidence',to_jsonb(p.evidence_id)),('pages',CASE WHEN p.page_no IS NOT NULL THEN jsonb_build_object('reading_id',p.reading_id,'page_no',p.page_no) END)) x(family,value)
    WHERE x.value IS NOT NULL
    UNION ALL SELECT x.family,x.value FROM jsonb_array_elements_text(reps->'chunks') ids JOIN doc.chunk ch ON ch.id=ids::uuid
     CROSS JOIN LATERAL (VALUES ('readings',to_jsonb(ch.reading_id)),('documents',to_jsonb(ch.document_id))) x(family,value)
    UNION ALL SELECT x.family,x.value FROM jsonb_array_elements_text(reps->'tables') ids JOIN doc.doc_table t ON t.id=ids::uuid
     CROSS JOIN LATERAL (VALUES ('readings',to_jsonb(t.reading_id)),('documents',to_jsonb(t.document_id))) x(family,value)
    UNION ALL SELECT 'tables',x->'table_id' FROM jsonb_array_elements(reps->'cells') x
    UNION ALL SELECT 'chunks',x->'chunk_id' FROM jsonb_array_elements(reps->'embeddings') x
    UNION ALL SELECT 'chunks',x->'chunk_id' FROM jsonb_array_elements(reps->'chunk_passages') x
    UNION ALL SELECT 'passages',x->'passage_id' FROM jsonb_array_elements(reps->'chunk_passages') x
   ), supplied AS (
    SELECT 'readings' family,x value FROM jsonb_array_elements(body->'readings') x
    UNION ALL SELECT family,x FROM jsonb_each(reps) r(family,items) CROSS JOIN LATERAL jsonb_array_elements(items) x
     WHERE family IN ('documents','evidence','pages','tables','chunks','passages')
   ) SELECT * FROM needed EXCEPT SELECT * FROM supplied
  ) THEN RAISE EXCEPTION 'manifest identity closure missing' USING ERRCODE='23514'; END IF;
 END IF;
END $$;

-- Bound sort/hash workspace for the <=8 MiB, <=100,000-identity request;
-- keep the existing statement timeout and every admission predicate.
CREATE OR REPLACE FUNCTION serve.register_manifest(c jsonb,body jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET work_mem='32MB' AS $$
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
 pending:=CASE WHEN allowed='{}'::jsonb THEN identities ELSE serve._manifest_difference(identities,allowed) END;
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

RESET ROLE;
