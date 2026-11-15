-- ED: K11. Historical rows remain immutable; serving projects safe strength.
CREATE FUNCTION doc.numeric_eligible(value_num numeric, strength text, page_status text,
 flags text[], policy_checked boolean) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE SET search_path=pg_catalog,pg_temp AS $$
 SELECT coalesce(value_num IS NOT NULL AND strength IN ('native_verified','text_layer_verified')
  AND page_status IN ('accepted','accepted_with_flags') AND policy_checked
  AND flags IS NOT NULL AND array_position(flags,NULL) IS NULL
  AND flags <@ ARRAY['symbol_zero','rounded_to_zero','symbol_dot','not_applicable','empty_cell',
                    'low_reliability','revised','read_ocr']::text[],false)
$$;
REVOKE ALL ON FUNCTION doc.numeric_eligible(numeric,text,text,text[],boolean) FROM PUBLIC;
GRANT USAGE ON SCHEMA doc TO rail_document_reader;
GRANT EXECUTE ON FUNCTION doc.numeric_eligible(numeric,text,text,text[],boolean) TO view_owner,rail_document_reader,admin_ro;

CREATE OR REPLACE VIEW agent_v.table_cells WITH(security_barrier=true) AS
 SELECT (jsonb_populate_record(NULL::doc.table_cell,to_jsonb(c.*) || jsonb_build_object('strength',
  CASE WHEN c.strength IN ('native_verified','text_layer_verified') AND NOT doc.numeric_eligible(
    c.value_num,c.strength,p.status,c.flags,t.checks @> '{"items":[{"code":"numeric_quality_v1","status":"pass"}]}')
  THEN 'text_layer_unchecked' ELSE c.strength END))).*
 FROM doc.table_cell c JOIN agent_v.tables t ON t.id=c.table_id
 LEFT JOIN doc.page p ON p.reading_id=t.reading_id AND p.page_no=c.page_no;

CREATE OR REPLACE FUNCTION agent_v.evidence_rows() RETURNS SETOF raw.evidence
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 SELECT (jsonb_populate_record(NULL::raw.evidence,to_jsonb(e) || jsonb_build_object('strength',
  CASE WHEN e.selector_type='table_cell' AND e.strength IN ('native_verified','text_layer_verified')
   AND NOT EXISTS(SELECT FROM agent_v.table_cells c WHERE c.evidence_id=e.id
      AND c.strength IN ('native_verified','text_layer_verified'))
   THEN 'text_layer_unchecked' ELSE e.strength END))).*
 FROM raw.evidence e WHERE EXISTS(SELECT FROM agent_v.records r WHERE r.evidence_id=e.id)
 OR EXISTS(SELECT FROM agent_v.passages p WHERE p.evidence_id=e.id)
 OR EXISTS(SELECT FROM agent_v.table_cells c WHERE c.evidence_id=e.id)
 OR EXISTS(SELECT FROM agent_v.observations o WHERE o.evidence_id=e.id)
$$;
CREATE VIEW admin.v_document_numeric_quality AS
 SELECT t.reading_id,c.table_id,c.r,c.c,c.page_no,c.value_num,c.unit,c.row_header,c.col_header,
 c.strength AS stored_strength,
 CASE WHEN c.strength IN ('native_verified','text_layer_verified') AND NOT q.eligible
      THEN 'text_layer_unchecked' ELSE c.strength END AS effective_strength,
 q.eligible AS verified_numeric,q.eligible AND d.retention='original_bytes' AS verdict_eligible,
 c.flags,p.status AS page_status,
 t.checks @> '{"items":[{"code":"numeric_quality_v1","status":"pass"}]}' AS policy_checked
 FROM doc.table_cell c JOIN doc.doc_table t ON t.id=c.table_id
 JOIN doc.document d ON d.id=t.document_id
 LEFT JOIN doc.page p ON p.reading_id=t.reading_id AND p.page_no=c.page_no
 CROSS JOIN LATERAL (SELECT doc.numeric_eligible(c.value_num,c.strength,p.status,c.flags,
 t.checks @> '{"items":[{"code":"numeric_quality_v1","status":"pass"}]}') AS eligible) q;
ALTER VIEW admin.v_document_numeric_quality OWNER TO view_owner;
GRANT SELECT ON admin.v_document_numeric_quality TO admin_ro;
