-- pgweb: title="01 Flows and attempt counts" host="*" user="admin_ro" mode="readonly"
-- A retry is a separate attempt. NULL flow_key denotes a directly submitted unit.
SELECT workspace_id, flow_key,
       count(*) AS attempt_count,
       count(DISTINCT job_id) AS job_count,
       count(*) FILTER (WHERE status = 'failed') AS failed_attempts,
       count(*) FILTER (WHERE status = 'held') AS held_attempts,
       count(*) FILTER (WHERE status = 'queued') AS queued_attempts,
       count(*) FILTER (WHERE status = 'running') AS running_attempts,
       count(*) FILTER (WHERE status = 'succeeded') AS succeeded_attempts,
       count(*) FILTER (WHERE status = 'cancelled') AS cancelled_attempts,
       max(finished_at) FILTER (WHERE status = 'succeeded') AS last_success
FROM admin.v_flow_runs
GROUP BY workspace_id, flow_key
ORDER BY workspace_id, flow_key NULLS LAST;
