-- pgweb: title="02 Jobs and schedules" host="*" user="admin_ro" mode="readonly"
SELECT id, flow_key, job_key, processor_key, enabled, schedule, timezone,
       last_planned_window, next_due_at
FROM admin.v_jobs
ORDER BY flow_key, job_key, id
LIMIT 200;
