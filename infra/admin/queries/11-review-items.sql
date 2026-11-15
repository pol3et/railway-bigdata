-- pgweb: title="11 Review items and applied decisions" host="*" user="admin_ro" mode="readonly"
SELECT workspace_id, id, kind, subject_record_id, payload_sha256, origin,
       group_key, priority, created_at, decision_label, decided_at
FROM admin.v_review_items
ORDER BY priority DESC, created_at, id
LIMIT 200;
