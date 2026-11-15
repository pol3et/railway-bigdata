-- pgweb: title="05 Messages and stored parts" host="*" user="admin_ro" mode="readonly"
SELECT workspace_id, conversation_id, id, seq, role, author_user_id,
       agent_run_id, parts, selection, answer_to, created_at
FROM admin.v_messages
ORDER BY workspace_id, conversation_id, seq, id
LIMIT 200;
