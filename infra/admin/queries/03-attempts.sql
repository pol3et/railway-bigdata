-- pgweb: title="03 Run attempts including failed and held" host="*" user="admin_ro" mode="readonly"
SELECT workspace_id, id, flow_key, job_key, processor_key, root_run_id,
       parent_run_id, retry_of_run_id, attempt, final, status, hold_reason,
       error_code, error_detail, lane, queue_key, priority, run_after,
       cancel_requested, queued_at, started_at, finished_at, lease_expires_at,
       conversation_id, agent_run_id
FROM admin.v_flow_runs
ORDER BY queued_at DESC, id DESC
LIMIT 200;
