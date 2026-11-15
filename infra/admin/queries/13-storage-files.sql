-- pgweb: title="13 Registered files oldest use first" host="*" user="admin_ro" mode="readonly"
SELECT sha256, storage_key, artifact_class, media_type, byte_count, source_id,
       source_key, retention_class, durability, state, stored_at, last_use, source_artifact_sha
FROM admin.v_storage
ORDER BY last_use, sha256
LIMIT 200;
