-- Rank document candidates before expanding their passage identities. No table
-- changes: existing publication pointers, clocks and admission remain authority.
SET ROLE view_owner;
GRANT CREATE ON SCHEMA agent_v TO data_owner;
SET ROLE data_owner;

-- Compilation overhead is material for this bounded, short-lived snapshot.
ALTER FUNCTION serve.register_manifest(jsonb,jsonb) SET jit=off;

CREATE FUNCTION agent_v.document_candidates(source_at timestamptz,system_at timestamptz,question text,lexical_query text)
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET jit=off AS $$
DECLARE result jsonb;
BEGIN
 PERFORM serve._capability('rail_document_reader');
 IF char_length(question)>20000 OR char_length(lexical_query)>100000 THEN
  RAISE EXCEPTION 'document question bound exceeded' USING ERRCODE='54000';
 END IF;
 WITH publications AS MATERIALIZED (
  SELECT d.id,d.title,ds.title dataset_title,m.body FROM doc.document d
  JOIN raw.manifest m ON m.sha256=d.generation_manifest_sha
  JOIN core.edition ed ON ed.id=d.edition_id JOIN core.dataset ds ON ds.id=ed.dataset_id
  WHERE EXISTS(SELECT FROM serve._manifest_occurrences(d.edition_id,source_at,system_at))
 ), generations AS MATERIALIZED (
  SELECT p.id,f.key family,g.body FROM publications p CROSS JOIN LATERAL jsonb_each_text(p.body->'families') f
  JOIN raw.manifest g ON g.sha256=f.value
 ), counts AS (
  SELECT p.id,coalesce(sum(jsonb_array_length(g.body->'members')) FILTER(WHERE family='passages'),0)::bigint np,
   coalesce(sum(jsonb_array_length(g.body->'members')) FILTER(WHERE family='tables'),0)::bigint nt,
   coalesce(sum(jsonb_array_length(g.body->'members')) FILTER(WHERE family='chunks_embeddings'),0)::bigint nc,
   coalesce(sum(jsonb_array_length(g.body->'members')) FILTER(WHERE family='claims'),0)::bigint nr,
   coalesce(sum(jsonb_array_length(g.body->'pages')),0)::bigint pg,
   coalesce(sum(jsonb_array_length(g.body->'embedding_keys')),0)::bigint ne,count(g.id) ng
  FROM publications p LEFT JOIN generations g ON g.id=p.id GROUP BY p.id
 ), table_ids AS MATERIALIZED (
  SELECT g.id document_id,(x->>'id')::uuid id FROM generations g CROSS JOIN LATERAL jsonb_array_elements(g.body->'members') x WHERE family='tables'
 ), chunk_ids AS MATERIALIZED (
  SELECT g.id document_id,(x->>'id')::uuid id FROM generations g CROSS JOIN LATERAL jsonb_array_elements(g.body->'members') x WHERE family='chunks_embeddings'
 ), sizes AS (
  SELECT n.*, (SELECT count(*) FROM table_ids t JOIN doc.table_cell c ON c.table_id=t.id WHERE t.document_id=n.id) cells,
   (SELECT count(*) FROM chunk_ids ch JOIN doc.chunk_passage cp ON cp.chunk_id=ch.id WHERE ch.document_id=n.id) links,
   (SELECT count(DISTINCT reading_id) FROM (
    SELECT (x->>'reading_id')::uuid reading_id FROM generations g CROSS JOIN LATERAL jsonb_array_elements(g.body->'pages') x WHERE g.id=n.id
    UNION ALL SELECT p.reading_id FROM generations g CROSS JOIN LATERAL jsonb_array_elements(g.body->'members') x
      JOIN doc.passage p ON p.id=(x->>'id')::uuid WHERE g.id=n.id AND g.family='passages'
    UNION ALL SELECT p.reading_id FROM table_ids t JOIN doc.doc_table dt ON dt.id=t.id JOIN doc.passage p ON p.id=dt.passage_id WHERE t.document_id=n.id
    UNION ALL SELECT t.reading_id FROM table_ids ti JOIN doc.doc_table t ON t.id=ti.id WHERE ti.document_id=n.id
    UNION ALL SELECT ch.reading_id FROM chunk_ids ci JOIN doc.chunk ch ON ch.id=ci.id WHERE ci.document_id=n.id
    UNION ALL SELECT r.reading_id FROM generations g CROSS JOIN LATERAL jsonb_array_elements(g.body->'members') x
      JOIN core.record r ON r.id=(x->>'id')::uuid WHERE g.id=n.id AND g.family='claims'
   ) reading_ids) rd
  FROM counts n
 ), scores AS (
  SELECT ch.document_id,max(ts_rank_cd(ch.lex,websearch_to_tsquery(ch.search_cfg,lexical_query),32)) score
  FROM chunk_ids ci JOIN doc.chunk ch ON ch.id=ci.id
  WHERE ch.lex @@ websearch_to_tsquery(ch.search_cfg,lexical_query) GROUP BY ch.document_id
 ), ranked AS (
  SELECT p.id,p.title,p.dataset_title,
   (strpos(lower(question),p.id::text)>0 OR (length(p.title)>0 AND strpos(lower(question),lower(p.title))>0)
    OR (length(p.dataset_title)>0 AND strpos(lower(question),lower(p.dataset_title))>0)) named,
   coalesce(sc.score,0)+ts_rank_cd(to_tsvector('simple',coalesce(p.title,'')||' '||p.dataset_title),websearch_to_tsquery('simple',lexical_query),32) score,
   -- Upper bounds count repeated page/read/input identities instead of assuming
   -- deduplication. The fixed schema bounds each serialized identity below.
   2*np+2*nt+nc+2*cells+links+ne+pg+2*rd+ng+2 identity_bound,
   1024+40*(2*np+2*nt+nc+cells+rd+1)+112*(cells+links)+96*pg+400*ne+68*(rd+ng)+164 metadata_bound
  FROM publications p JOIN sizes s ON s.id=p.id LEFT JOIN scores sc ON sc.document_id=p.id
 ) SELECT coalesce(jsonb_agg(jsonb_build_object('document_id',id,'title',coalesce(title,dataset_title),'named',coalesce(named,false),
   'score',score,'identity_bound',identity_bound,'metadata_bound',metadata_bound) ORDER BY score DESC,id),'[]') INTO result FROM ranked;
 RETURN result;
END $$;

CREATE FUNCTION doc.bounded_manifest_candidates(source_asof timestamptz,system_asof timestamptz,documents uuid[]) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp SET jit=off AS $$
 WITH gen AS MATERIALIZED (SELECT p.document_id,f.key family,g.sha256 sha,g.body FROM doc.selected_manifests(source_asof,system_asof) p CROSS JOIN LATERAL jsonb_each_text(p.body->'families') f JOIN raw.manifest g ON g.sha256=f.value WHERE p.document_id=ANY(documents)),
 members AS MATERIALIZED (SELECT g.document_id,g.family,(x->>'id')::uuid id FROM gen g CROSS JOIN LATERAL jsonb_array_elements(g.body->'members') x),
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
REVOKE ALL ON FUNCTION doc.bounded_manifest_candidates(timestamptz,timestamptz,uuid[]) FROM PUBLIC;

CREATE FUNCTION agent_v.document_snapshot_candidates(source_at timestamptz,system_at timestamptz,documents uuid[])
RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET jit=off AS $$
DECLARE result jsonb;
BEGIN
 PERFORM serve._capability('rail_document_reader');
 result:=doc.bounded_manifest_candidates(source_at,system_at,documents);
 IF octet_length(result::text)>8388608 OR serve._manifest_entries(result)>100000 THEN
  RAISE EXCEPTION 'manifest candidate bound exceeded' USING ERRCODE='54000';
 END IF;
 RETURN serve._canonical_manifest(result);
END $$;
REVOKE ALL ON FUNCTION agent_v.document_candidates(timestamptz,timestamptz,text,text),
 agent_v.document_snapshot_candidates(timestamptz,timestamptz,uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.document_candidates(timestamptz,timestamptz,text,text),
 agent_v.document_snapshot_candidates(timestamptz,timestamptz,uuid[]) TO rail_document_reader;
RESET ROLE;
SET ROLE view_owner;
REVOKE CREATE ON SCHEMA agent_v FROM data_owner;
RESET ROLE;
