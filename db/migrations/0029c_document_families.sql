SET ROLE data_owner;
ALTER TABLE doc.document ADD COLUMN generation_manifest_sha text REFERENCES raw.manifest(sha256) ON DELETE RESTRICT;
RESET ROLE;
SET ROLE data_owner;
DROP TRIGGER reject_change ON doc.document;
CREATE TRIGGER reject_change BEFORE DELETE OR TRUNCATE ON doc.document FOR EACH STATEMENT EXECUTE FUNCTION core.reject_change();
CREATE FUNCTION doc.guard_manifest_pointer() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF current_user<>'data_owner' OR current_setting('railway.advancing_document',true) IS DISTINCT FROM NEW.id::text
 OR (to_jsonb(OLD)-'generation_manifest_sha') IS DISTINCT FROM (to_jsonb(NEW)-'generation_manifest_sha') THEN
  RAISE EXCEPTION 'Only family publication may advance the document' USING ERRCODE='42501'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER document_pointer BEFORE UPDATE ON doc.document FOR EACH ROW EXECUTE FUNCTION doc.guard_manifest_pointer();
ALTER TABLE doc.chunk ADD COLUMN generation_sha text REFERENCES raw.manifest(sha256) ON DELETE RESTRICT;
ALTER TABLE doc.chunk DROP CONSTRAINT chunk_reading_id_ordinal_key;
CREATE UNIQUE INDEX chunk_generation_ordinal ON doc.chunk(generation_sha,ordinal) WHERE generation_sha IS NOT NULL;
CREATE UNIQUE INDEX chunk_legacy_ordinal ON doc.chunk(reading_id,ordinal) WHERE generation_sha IS NULL;

CREATE FUNCTION doc.lock_publication(document_id uuid) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE src uuid; ds uuid;
BEGIN
 PERFORM core._require_writer(ARRAY['doc_writer']);
 PERFORM raw.manifest_write_lock();
 SELECT d.source_id,d.id INTO STRICT src,ds FROM core.dataset d JOIN core.edition e ON e.dataset_id=d.id
 JOIN doc.document doc ON doc.edition_id=e.id WHERE doc.id=document_id;
 PERFORM pg_advisory_xact_lock(hashtextextended('capture:'||src::text,0));
 PERFORM 1 FROM core.dataset WHERE id=ds FOR UPDATE;
 PERFORM 1 FROM doc.document WHERE id=document_id FOR UPDATE;
 RETURN src;
END $$;
CREATE FUNCTION doc.validate_generation(document_id uuid,family text,sha text) RETURNS void
LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; item jsonb; rd core.reading; member_doc uuid; member_reading uuid; member_page integer; table_pages integer[];
 expected_kind text; declared_pages integer[]; d doc.document; src uuid;
BEGIN
 SELECT * INTO STRICT d FROM doc.document WHERE id=document_id;
 SELECT ds.source_id INTO src FROM core.edition e JOIN core.dataset ds ON ds.id=e.dataset_id WHERE e.id=d.edition_id;
 SELECT m.body INTO b FROM raw.manifest m JOIN raw.artifact a ON a.sha256=m.sha256
 WHERE m.sha256=sha AND m.kind='document_generation' AND a.source_id=src;
 IF b IS NULL OR b->>'document_id' IS DISTINCT FROM document_id::text OR b->>'family' IS DISTINCT FROM family THEN
  RAISE EXCEPTION 'Invalid document generation identity' USING ERRCODE='23514'; END IF;
 expected_kind:=CASE family WHEN 'passages' THEN 'passage' WHEN 'tables' THEN 'table' WHEN 'chunks_embeddings' THEN 'chunk' ELSE 'claim' END;
 IF EXISTS(SELECT FROM jsonb_array_elements(b->'members') x GROUP BY x->>'id' HAVING count(*)>1)
 OR EXISTS(SELECT FROM jsonb_array_elements(b->'pages') x GROUP BY x->>'page_no' HAVING count(*)>1) THEN
  RAISE EXCEPTION 'Duplicate generation identity'; END IF;
 FOR item IN SELECT * FROM jsonb_array_elements(b->'pages') LOOP
  PERFORM raw._manifest_keys(item,ARRAY['page_no','reading_id']);
  SELECT r.* INTO rd FROM core.reading r JOIN doc.page p ON p.reading_id=r.id
  WHERE r.id=(item->>'reading_id')::uuid AND p.page_no=(item->>'page_no')::integer;
  IF rd.id IS NULL OR rd.role<>'primary' OR rd.status<>'published' OR rd.input_manifest_sha IS NULL OR rd.edition_id<>d.edition_id THEN
   RAISE EXCEPTION 'Invalid generation page' USING ERRCODE='23514'; END IF;
 END LOOP;
 FOR item IN SELECT * FROM jsonb_array_elements(b->'members') LOOP
  PERFORM raw._manifest_keys(item,ARRAY['kind','id']);
  IF item->>'kind' IS DISTINCT FROM expected_kind THEN RAISE EXCEPTION 'Wrong generation member kind'; END IF;
  member_doc:=NULL; member_reading:=NULL;member_page:=NULL;table_pages:=NULL;
  IF family='passages' THEN
   SELECT p.document_id,p.reading_id,p.page_no INTO member_doc,member_reading,member_page FROM doc.passage p WHERE p.id=(item->>'id')::uuid;
  ELSIF family='tables' THEN
   SELECT t.document_id,t.reading_id,t.pages INTO member_doc,member_reading,table_pages FROM doc.doc_table t WHERE t.id=(item->>'id')::uuid;
  ELSIF family='chunks_embeddings' THEN
   SELECT c.document_id,c.reading_id INTO member_doc,member_reading FROM doc.chunk c WHERE c.id=(item->>'id')::uuid AND EXISTS(SELECT FROM raw.manifest own WHERE own.sha256=c.generation_sha AND own.kind='document_generation'
    AND own.body->>'document_id'=validate_generation.document_id::text AND own.body->'depends_on'=b->'depends_on'
    AND own.body->'members' @> jsonb_build_array(jsonb_build_object('kind','chunk','id',c.id)));
  ELSE
   SELECT p.document_id,r.reading_id INTO member_doc,member_reading FROM fact.claim c
    JOIN core.record r ON r.id=c.id JOIN doc.passage p ON p.id=c.passage_id WHERE c.id=(item->>'id')::uuid;
  END IF;
  SELECT * INTO rd FROM core.reading WHERE id=member_reading;
  IF member_doc IS DISTINCT FROM document_id OR rd.id IS NULL OR rd.status<>'published' OR rd.role<>'primary'
   OR rd.input_manifest_sha IS NULL OR rd.edition_id<>d.edition_id THEN
   RAISE EXCEPTION 'Invalid generation member or reading status' USING ERRCODE='23514'; END IF;
  IF member_page IS NOT NULL AND NOT b->'pages' @> jsonb_build_array(jsonb_build_object('page_no',member_page,'reading_id',member_reading)) THEN
   RAISE EXCEPTION 'Generation member page missing' USING ERRCODE='23514'; END IF;
  IF table_pages IS NOT NULL AND EXISTS(SELECT FROM unnest(table_pages) n WHERE NOT b->'pages' @>
   jsonb_build_array(jsonb_build_object('page_no',n,'reading_id',member_reading))) THEN
   RAISE EXCEPTION 'Split multipage table' USING ERRCODE='23514'; END IF;
 END LOOP;
 IF family='chunks_embeddings' THEN
  IF EXISTS(SELECT FROM jsonb_array_elements(b->'embedding_keys') x WHERE NOT b->'members' @> jsonb_build_array(jsonb_build_object('kind','chunk','id',x->'chunk_id'))
    OR NOT EXISTS(SELECT FROM doc.chunk_embedding e WHERE e.chunk_id=(x->>'chunk_id')::uuid AND e.model=x->>'model'
      AND e.model_revision=x->>'model_revision' AND e.state='ready')) THEN RAISE EXCEPTION 'Invalid generation embedding'; END IF;
  IF EXISTS(SELECT FROM doc.chunk_passage cp JOIN jsonb_array_elements(b->'members') x ON cp.chunk_id=(x->>'id')::uuid
   WHERE NOT EXISTS(SELECT FROM raw.manifest m WHERE m.sha256=b#>>'{depends_on,passages}'
    AND m.body->'members' @> jsonb_build_array(jsonb_build_object('kind','passage','id',cp.passage_id)))
   AND NOT EXISTS(SELECT FROM raw.manifest tm JOIN jsonb_array_elements(tm.body->'members') x ON true JOIN doc.doc_table t ON t.id=(x->>'id')::uuid WHERE tm.sha256=b#>>'{depends_on,tables}' AND t.passage_id=cp.passage_id)) THEN
   RAISE EXCEPTION 'Chunk has incompatible passage dependency'; END IF;
 ELSIF family='claims' THEN
  IF EXISTS(SELECT FROM fact.claim c JOIN jsonb_array_elements(b->'members') x ON c.id=(x->>'id')::uuid
   WHERE NOT EXISTS(SELECT FROM raw.manifest m WHERE m.sha256=b#>>'{depends_on,passages}'
    AND m.body->'members' @> jsonb_build_array(jsonb_build_object('kind','passage','id',c.passage_id)))) THEN
   RAISE EXCEPTION 'Claim has incompatible passage dependency'; END IF;
 ELSIF b->'embedding_keys'<>'[]'::jsonb THEN RAISE EXCEPTION 'Embeddings require chunks family'; END IF;
END $$;
CREATE FUNCTION doc.advance_manifest(document_id uuid,expected_sha text,next_sha text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE current_sha text; b jsonb; family text; generation text; deps jsonb; previous text;
BEGIN
 PERFORM doc.lock_publication(document_id);
 SELECT generation_manifest_sha INTO current_sha FROM doc.document WHERE id=document_id;
 IF current_sha=next_sha THEN RETURN next_sha; END IF;
 IF current_sha IS DISTINCT FROM expected_sha THEN RAISE EXCEPTION 'GENERATION_CONFLICT' USING ERRCODE='40001'; END IF;
 SELECT body INTO b FROM raw.manifest WHERE sha256=next_sha AND kind='document_manifest';
 IF b IS NULL OR b->>'document_id' IS DISTINCT FROM document_id::text THEN RAISE EXCEPTION 'Invalid document manifest'; END IF;
 FOR family,generation IN SELECT key,value FROM jsonb_each_text(b->'families') LOOP
  IF generation IS NULL THEN CONTINUE; END IF;
  PERFORM doc.validate_generation(document_id,family,generation);
  SELECT body->'depends_on' INTO deps FROM raw.manifest WHERE sha256=generation;
  IF family IN ('chunks_embeddings','claims') AND (deps->'passages' IS DISTINCT FROM b#>'{families,passages}'
   OR deps->'tables' IS DISTINCT FROM b#>'{families,tables}') THEN RAISE EXCEPTION 'GENERATION_CONFLICT: dependencies'; END IF;
 END LOOP;
 previous:=current_setting('railway.advancing_document',true);
 PERFORM set_config('railway.advancing_document',document_id::text,true);
 UPDATE doc.document SET generation_manifest_sha=next_sha WHERE id=document_id;
 PERFORM set_config('railway.advancing_document',coalesce(previous,''),true);
 RETURN next_sha;
END $$;
REVOKE ALL ON FUNCTION doc.guard_manifest_pointer(),doc.lock_publication(uuid),doc.validate_generation(uuid,text,text),doc.advance_manifest(uuid,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION doc.lock_publication(uuid),doc.advance_manifest(uuid,text,text) TO doc_writer;
GRANT SELECT (id,edition_id,artifact_sha,generation_manifest_sha) ON doc.document TO doc_writer;
RESET ROLE;
