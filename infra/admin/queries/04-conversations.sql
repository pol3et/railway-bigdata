-- pgweb: title="04 Conversations and exact message counts" host="*" user="admin_ro" mode="readonly"
SELECT c.workspace_id, c.id, c.title, c.status, c.created_by, c.created_at,
       c.trashed_at, c.report_id,
       (SELECT count(*) FROM admin.v_messages m
        WHERE m.workspace_id = c.workspace_id AND m.conversation_id = c.id) AS message_count
FROM admin.v_conversations c
ORDER BY c.created_at DESC, c.id DESC
LIMIT 200;
