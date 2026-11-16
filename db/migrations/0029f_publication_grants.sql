-- EP: public reads use capability-checking, view-owner functions only.
SET ROLE data_owner;
GRANT EXECUTE ON FUNCTION serve._manifest_candidates(text,timestamptz,timestamptz),serve._canonical_manifest(jsonb),serve._manifest_entries(jsonb),
 serve._manifest(jsonb,text),serve._capability(text),core._actor(),serve._keys(jsonb,text[],text[]),serve._context(jsonb,boolean) TO view_owner;
GRANT USAGE ON SCHEMA core,raw TO admin_ops;
GRANT SELECT ON raw.manifest,raw.artifact,core.reading TO admin_ops;
GRANT EXECUTE ON FUNCTION raw.storage_lock(text) TO admin_ops;
GRANT SELECT ON core.reading,core.edition,core.dataset,doc.parse_run,doc.page,doc.passage,doc.doc_table,doc.table_cell,doc.chunk,doc.chunk_passage,doc.chunk_embedding TO doc_writer;
GRANT EXECUTE ON FUNCTION raw.manifest_write_lock() TO admin_ops;
RESET ROLE;
ALTER FUNCTION agent_v.manifest_candidates(text,timestamptz,timestamptz) OWNER TO view_owner;
ALTER FUNCTION agent_v.manifest_search(jsonb,text,jsonb,jsonb) OWNER TO view_owner;
SET ROLE view_owner;
CREATE FUNCTION agent_v.family_members() RETURNS TABLE(document_id uuid,family text,id uuid)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF core._actor()<>'admin_ro' THEN PERFORM serve._capability('rail_document_reader'); END IF;
 RETURN QUERY SELECT * FROM doc.selected_members(statement_timestamp(),statement_timestamp())
 UNION SELECT t.document_id,'passages',t.passage_id FROM doc.doc_table t JOIN doc.selected_members(statement_timestamp(),statement_timestamp()) m ON m.id=t.id AND m.family='tables';
END $$;
CREATE FUNCTION agent_v.family_generations() RETURNS TABLE(document_id uuid,family text,sha text,body jsonb)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 IF core._actor()<>'admin_ro' THEN PERFORM serve._capability('rail_document_reader'); END IF;
 RETURN QUERY SELECT * FROM doc.selected_generations(statement_timestamp(),statement_timestamp());
END $$;
REVOKE ALL ON FUNCTION agent_v.family_members(),agent_v.family_generations() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.family_members(),agent_v.family_generations() TO rail_document_reader,admin_ro;
CREATE OR REPLACE VIEW agent_v.passages WITH(security_barrier=true) AS SELECT p.* FROM doc.passage p JOIN agent_v.family_members() m ON m.id=p.id AND m.family='passages';
CREATE OR REPLACE VIEW agent_v.tables WITH(security_barrier=true) AS SELECT t.* FROM doc.doc_table t JOIN agent_v.family_members() m ON m.id=t.id AND m.family='tables';
CREATE OR REPLACE VIEW agent_v.chunks WITH(security_barrier=true) AS SELECT c.id,c.reading_id,c.ordinal,c.document_id,c.search_text,c.heading_path,c.language,c.search_cfg,c.token_count,c.lex FROM doc.chunk c JOIN agent_v.family_members() m ON m.id=c.id AND m.family='chunks_embeddings';
CREATE OR REPLACE VIEW agent_v.pages WITH(security_barrier=true) AS SELECT p.* FROM doc.page p WHERE EXISTS(SELECT FROM agent_v.family_generations() g
 WHERE g.body->'pages' @> jsonb_build_array(jsonb_build_object('reading_id',p.reading_id,'page_no',p.page_no)));
CREATE OR REPLACE VIEW agent_v.chunk_embeddings WITH(security_barrier=true) AS SELECT e.* FROM doc.chunk_embedding e JOIN agent_v.chunks c ON c.id=e.chunk_id
 WHERE e.state='ready' AND EXISTS(SELECT FROM agent_v.family_generations() g WHERE g.family='chunks_embeddings'
 AND g.body->'embedding_keys' @> jsonb_build_array(jsonb_build_object('chunk_id',e.chunk_id,'model',e.model,'model_revision',e.model_revision)));
RESET ROLE;
