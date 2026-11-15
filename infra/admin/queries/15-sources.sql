-- pgweb: title="15 Registered sources" host="*" user="admin_ro" mode="readonly"
SELECT id, source_key, publisher_label, kind, home_url, licence_note, reuse_class, created_at
FROM admin.v_sources
ORDER BY source_key, id
LIMIT 200;
