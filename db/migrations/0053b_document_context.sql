-- Adjacent PDF labels and values may have different detected languages and
-- therefore different chunks. Context remains confined to frozen page members.
SET ROLE view_owner;
CREATE OR REPLACE FUNCTION agent_v.manifest_neighbors(c jsonb,sha text,ids uuid[]) RETURNS jsonb
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE b jsonb; neighbors uuid[];
BEGIN
 PERFORM serve._capability('rail_document_reader');
 b:=serve._manifest(c,sha);
 IF ids IS NULL OR cardinality(ids)>20 OR array_position(ids,NULL) IS NOT NULL THEN
  RAISE EXCEPTION 'neighbor read limit exceeded' USING ERRCODE='22023';
 END IF;
 SELECT coalesce(array_agg(DISTINCT n.id),'{}'::uuid[]) INTO neighbors
 FROM doc.passage a JOIN doc.passage n ON n.document_id=a.document_id
  AND n.reading_id=a.reading_id AND n.page_no=a.page_no AND n.ordinal=a.ordinal+1
 WHERE a.id=ANY(ids) AND b#>'{representations,passages}' @> jsonb_build_array(a.id)
  AND b#>'{representations,passages}' @> jsonb_build_array(n.id);
 RETURN agent_v.manifest_rows(c,sha,'passages',neighbors);
END $$;
REVOKE ALL ON FUNCTION agent_v.manifest_neighbors(jsonb,text,uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.manifest_neighbors(jsonb,text,uuid[]) TO rail_document_reader;
RESET ROLE;
