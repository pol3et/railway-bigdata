-- pgweb: title="14 Documents and retained originals" host="*" user="admin_ro" mode="readonly"
SELECT id, edition_id, artifact_sha, title, doc_type, issuer_label, languages,
       retention, display, rights_case
FROM admin.v_documents
ORDER BY id DESC
LIMIT 200;
