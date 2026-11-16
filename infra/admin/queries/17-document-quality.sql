-- pgweb: title="17 Document numeric quality" host="*" user="admin_ro" mode="readonly"
SELECT * FROM admin.v_document_numeric_quality
ORDER BY reading_id, table_id, r, c LIMIT 200;
