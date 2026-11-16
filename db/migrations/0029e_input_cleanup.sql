-- EI / K14: required lineage is stronger than force-removable citation protection.
SET ROLE data_owner;
CREATE FUNCTION raw.storage_required(p_sha text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
 WITH RECURSIVE roots(sha) AS (
  SELECT input_manifest_sha FROM core.reading WHERE status='published' AND input_manifest_sha IS NOT NULL
  UNION SELECT generation_manifest_sha FROM doc.document WHERE generation_manifest_sha IS NOT NULL
  UNION SELECT x->>'sha' FROM serve.evidence_manifest m,
   LATERAL jsonb_array_elements(coalesce(m.body#>'{representations,document_manifests}','[]')) x
 ), closure(sha) AS (
  SELECT sha FROM roots UNION SELECT dep FROM closure c JOIN raw.manifest m ON m.sha256=c.sha
   CROSS JOIN LATERAL raw.manifest_dependencies(m.kind,m.body) dep
 ) SELECT EXISTS(SELECT FROM closure WHERE sha=p_sha)
$$;
CREATE OR REPLACE FUNCTION raw.storage_cleanup_gate(p_sha text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
 LOCK TABLE raw.artifact,raw.evidence,doc.document,doc.page,doc.parse_run,core.reading,raw.manifest,serve.evidence_manifest IN SHARE MODE;
 PERFORM raw.storage_lock(p_sha);
 RETURN raw.storage_is_cited(p_sha);
END $$;
REVOKE ALL ON FUNCTION raw.storage_required(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION raw.storage_required(text) TO acq_writer,doc_writer,admin_ops;
RESET ROLE;
