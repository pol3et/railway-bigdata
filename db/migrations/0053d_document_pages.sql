-- Explicit, bounded page browsing uses the same frozen passage authority.
SET ROLE view_owner;
CREATE OR REPLACE FUNCTION agent_v.manifest_page_ids(c jsonb,sha text,document_id uuid,page integer,max_hits integer)
RETURNS uuid[] LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; result uuid[];
BEGIN
 PERFORM serve._capability('rail_document_reader');
 b:=serve._manifest(c,sha);
 IF page IS NULL OR page<1 OR max_hits IS NULL OR max_hits NOT BETWEEN 1 AND 20 THEN
  RAISE EXCEPTION 'invalid page bounds' USING ERRCODE='22023';
 END IF;
 IF document_id IS NULL OR NOT b#>'{representations,documents}' @> jsonb_build_array(document_id) THEN
  RAISE EXCEPTION 'document outside frozen collection' USING ERRCODE='42501';
 END IF;
 SELECT coalesce(array_agg(id ORDER BY ordinal),'{}'::uuid[]) INTO result FROM (
  SELECT p.id,p.ordinal FROM doc.passage p
  WHERE p.document_id=manifest_page_ids.document_id AND p.page_no=page
   AND b#>'{representations,passages}' @> jsonb_build_array(p.id)
   AND p.display<>'link_only' AND p.retention<>'metadata_only' AND p.strength<>'generated'
  ORDER BY p.ordinal,p.id LIMIT max_hits
 ) selected;
 RETURN result;
END $$;
REVOKE ALL ON FUNCTION agent_v.manifest_page_ids(jsonb,text,uuid,integer,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.manifest_page_ids(jsonb,text,uuid,integer,integer) TO rail_document_reader;
RESET ROLE;
