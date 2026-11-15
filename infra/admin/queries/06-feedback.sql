-- pgweb: title="06 Feedback current state including cleared" host="*" user="admin_ro" mode="readonly"
-- S's view retains the latest feedback per user and target. Historical rows remain in conv.feedback.
SELECT workspace_id, conversation_id, message_id, agent_run_id, user_id,
       target_kind, target_id, polarity, reason_tags, text, widget_versions_shown, created_at
FROM admin.v_feedback
ORDER BY created_at DESC, id DESC
LIMIT 200;
