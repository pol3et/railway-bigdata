-- pgweb: title="08 Daily ledger entries in micro USD" host="*" user="admin_ro" mode="readonly"
-- UTC day, signed integer micro USD; reservation/release are not additional paid spend.
SELECT day, workspace_id, role_label, allowance, kind, amount_micro_usd, entries
FROM admin.v_costs_daily
ORDER BY day DESC, workspace_id, role_label, allowance, kind;
