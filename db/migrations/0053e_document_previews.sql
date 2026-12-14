-- Cover words orient query construction; they never authorize quotations.
SET ROLE view_owner;
GRANT CREATE ON SCHEMA agent_v TO data_owner;
SET ROLE data_owner;
CREATE FUNCTION agent_v.document_cover_preview(document_id uuid,passages_sha text) RETURNS text
LANGUAGE sql STABLE SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce(left(string_agg(text,E'\n' ORDER BY ordinal),256),'') FROM (
  SELECT p.text,p.ordinal FROM doc.passage p JOIN doc.document d ON d.id=p.document_id
  JOIN admin.v_storage s ON s.sha256=d.artifact_sha AND s.state='present'
  JOIN raw.manifest m ON m.sha256=passages_sha
  WHERE p.document_id=document_cover_preview.document_id AND p.page_no=1
   AND m.body->'members' @> jsonb_build_array(jsonb_build_object('kind','passage','id',p.id))
   AND p.display<>'link_only' AND p.retention<>'metadata_only' AND p.strength<>'generated'
   AND d.display<>'link_only' AND d.retention<>'metadata_only'
  ORDER BY p.ordinal,p.id LIMIT 20
 ) cover
$$;
REVOKE ALL ON FUNCTION agent_v.document_cover_preview(uuid,text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION agent_v.document_candidates(source_at timestamptz,system_at timestamptz,question text,lexical_query text)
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
  SELECT p.id,p.title,p.dataset_title,p.body#>>'{families,passages}' passages_sha,
   (strpos(lower(question),p.id::text)>0 OR (length(p.title)>0 AND strpos(lower(question),lower(p.title))>0)
    OR (length(p.dataset_title)>0 AND strpos(lower(question),lower(p.dataset_title))>0)) named,
   coalesce(sc.score,0)+ts_rank_cd(to_tsvector('simple',coalesce(p.title,'')||' '||p.dataset_title),websearch_to_tsquery('simple',lexical_query),32) score,
   -- Upper bounds count repeated page/read/input identities instead of assuming
   -- deduplication. The fixed schema bounds each serialized identity below.
   2*np+2*nt+nc+2*cells+links+ne+pg+2*rd+ng+2 identity_bound,
   1024+40*(2*np+2*nt+nc+cells+rd+1)+112*(cells+links)+96*pg+400*ne+68*(rd+ng)+164 metadata_bound
  FROM publications p JOIN sizes s ON s.id=p.id LEFT JOIN scores sc ON sc.document_id=p.id
 ) SELECT coalesce(jsonb_agg(jsonb_build_object('document_id',id,'title',coalesce(title,dataset_title),'named',coalesce(named,false),
   'search_preview',agent_v.document_cover_preview(id,passages_sha),'search_preview_untrusted',true,
   'score',score,'identity_bound',identity_bound,'metadata_bound',metadata_bound) ORDER BY score DESC,id),'[]') INTO result FROM ranked;
 RETURN result;
END $$;

RESET ROLE;
SET ROLE view_owner;
REVOKE CREATE ON SCHEMA agent_v FROM data_owner;
RESET ROLE;
