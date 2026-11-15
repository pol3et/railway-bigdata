-- pgweb: title="09 Settled spend and outstanding reservations" host="*" user="admin_ro" mode="readonly"
-- Unknown usage retains its reservation. Adjustments remain visible separately.
-- Liability is the sum of all signed ledger entries; do not add reservation to settlement twice.
SELECT workspace_id, role_label, allowance,
       coalesce(sum(amount_micro_usd) FILTER (WHERE kind = 'settlement'), 0) AS settled_micro_usd,
       coalesce(sum(amount_micro_usd) FILTER (WHERE kind IN ('reservation', 'release')), 0) AS outstanding_reserved_micro_usd,
       coalesce(sum(amount_micro_usd) FILTER (WHERE kind = 'adjustment'), 0) AS adjustment_micro_usd,
       sum(amount_micro_usd) AS liability_micro_usd,
       sum(entries) AS entry_count
FROM admin.v_costs_daily
GROUP BY workspace_id, role_label, allowance
ORDER BY workspace_id, role_label, allowance;
