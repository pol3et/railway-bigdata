-- pgweb: title="12 Storage by retention source and state" host="*" user="admin_ro" mode="readonly"
-- Registered bytes are not a disk scan. Sum only state=present for current registered use.
-- Removed files retain provenance; dry-run cleanup does not change their state.
SELECT retention_class, source_id, source_key, state,
       count(*) AS file_count, sum(byte_count) AS byte_count,
       min(last_use) AS oldest_last_use, max(last_use) AS newest_last_use
FROM admin.v_storage
GROUP BY retention_class, source_id, source_key, state
ORDER BY retention_class, source_key, source_id, state;
