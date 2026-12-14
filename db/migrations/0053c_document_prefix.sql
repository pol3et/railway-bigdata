-- Normalized prefix terms cover inflected acronym forms without a synonym list.
SET ROLE view_owner;
CREATE OR REPLACE FUNCTION agent_v.document_query(cfg regconfig,query text) RETURNS tsquery
LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce(string_agg(quote_literal(term)||':*',' | '),'')::tsquery
 FROM unnest(tsvector_to_array(to_tsvector(cfg,query))) term
$$;
REVOKE ALL ON FUNCTION agent_v.document_query(regconfig,text) FROM PUBLIC;
RESET ROLE;
