-- Passage-only readers need not enumerate unrelated canonical record evidence.
SET ROLE view_owner;
CREATE FUNCTION agent_v.passage_evidence(ids uuid[])
RETURNS TABLE(id uuid,selector jsonb,retention text,display text,strength text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT e.id,e.selector,e.retention,e.display,
  CASE WHEN e.selector_type='table_cell' AND e.strength IN ('native_verified','text_layer_verified')
   AND NOT EXISTS(SELECT FROM agent_v.table_cells c WHERE c.evidence_id=e.id
      AND c.strength IN ('native_verified','text_layer_verified'))
   THEN 'text_layer_unchecked' ELSE e.strength END
 FROM raw.evidence e JOIN (
  SELECT DISTINCT p.evidence_id FROM agent_v.passages p WHERE p.id=ANY(ids)
 ) visible ON visible.evidence_id=e.id
$$;
REVOKE ALL ON FUNCTION agent_v.passage_evidence(uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION agent_v.passage_evidence(uuid[]) TO rail_document_reader;
RESET ROLE;
