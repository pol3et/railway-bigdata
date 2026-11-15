-- pgweb: title="16 Host budgets and pauses" host="*" user="admin_ro" mode="readonly"
SELECT host_key, rate_per_min, burst, max_concurrent, tokens, running,
       paused_until, pause_reason, consecutive_failures, refilled_at, updated_at
FROM admin.v_host_budgets
ORDER BY host_key
LIMIT 200;
