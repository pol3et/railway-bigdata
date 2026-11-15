-- pgweb: title="07 Cases and signal names" host="*" user="admin_ro" mode="readonly"
SELECT workspace_id, id, cluster_key, message_id, agent_run_id, signal_names,
       route, model_profile, severity, first_seen_at, last_seen_at
FROM admin.v_cases
ORDER BY last_seen_at DESC, id DESC
LIMIT 200;
