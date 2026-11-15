-- Lane AD canonical saved queries. Each named block is one native pgweb Local Query.
-- Run export_queries.py after editing; queries/*.sql are generated, checked-in exports.
-- Detail lists show the first 200 rows in stable order; aggregate queries cover all rows.
-- All timestamps are stored instants. Micro USD are signed integers, never floats.

-- name: 01-flows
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

-- name: 02-jobs
-- pgweb: title="02 Jobs and schedules" host="*" user="admin_ro" mode="readonly"
SELECT id, flow_key, job_key, processor_key, enabled, schedule, timezone,
       last_planned_window, next_due_at
FROM admin.v_jobs
ORDER BY flow_key, job_key, id
LIMIT 200;

-- name: 03-attempts
-- pgweb: title="03 Run attempts including failed and held" host="*" user="admin_ro" mode="readonly"
SELECT workspace_id, id, flow_key, job_key, processor_key, root_run_id,
       parent_run_id, retry_of_run_id, attempt, final, status, hold_reason,
       error_code, error_detail, lane, queue_key, priority, run_after,
       cancel_requested, queued_at, started_at, finished_at, lease_expires_at,
       conversation_id, agent_run_id
FROM admin.v_flow_runs
ORDER BY queued_at DESC, id DESC
LIMIT 200;

-- name: 04-conversations
-- pgweb: title="04 Conversations and exact message counts" host="*" user="admin_ro" mode="readonly"
SELECT c.workspace_id, c.id, c.title, c.status, c.created_by, c.created_at,
       c.trashed_at, c.report_id,
       (SELECT count(*) FROM admin.v_messages m
        WHERE m.workspace_id = c.workspace_id AND m.conversation_id = c.id) AS message_count
FROM admin.v_conversations c
ORDER BY c.created_at DESC, c.id DESC
LIMIT 200;

-- name: 05-messages
-- pgweb: title="05 Messages and stored parts" host="*" user="admin_ro" mode="readonly"
SELECT workspace_id, conversation_id, id, seq, role, author_user_id,
       agent_run_id, parts, selection, answer_to, created_at
FROM admin.v_messages
ORDER BY workspace_id, conversation_id, seq, id
LIMIT 200;

-- name: 06-feedback
-- pgweb: title="06 Feedback current state including cleared" host="*" user="admin_ro" mode="readonly"
-- S's view retains the latest feedback per user and target. Historical rows remain in conv.feedback.
SELECT workspace_id, conversation_id, message_id, agent_run_id, user_id,
       target_kind, target_id, polarity, reason_tags, text, widget_versions_shown, created_at
FROM admin.v_feedback
ORDER BY created_at DESC, id DESC
LIMIT 200;

-- name: 07-cases
-- pgweb: title="07 Cases and signal names" host="*" user="admin_ro" mode="readonly"
SELECT workspace_id, id, cluster_key, message_id, agent_run_id, signal_names,
       route, model_profile, severity, first_seen_at, last_seen_at
FROM admin.v_cases
ORDER BY last_seen_at DESC, id DESC
LIMIT 200;

-- name: 08-spending-daily
-- pgweb: title="08 Daily ledger entries in micro USD" host="*" user="admin_ro" mode="readonly"
-- UTC day, signed integer micro USD; reservation/release are not additional paid spend.
SELECT day, workspace_id, role_label, allowance, kind, amount_micro_usd, entries
FROM admin.v_costs_daily
ORDER BY day DESC, workspace_id, role_label, allowance, kind;

-- name: 09-spending-totals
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

-- name: 10-review-backlog
-- pgweb: title="10 Review backlog by kind" host="*" user="admin_ro" mode="readonly"
-- Backlog follows S's definition: items without an applied decision, not a count of proposals.
SELECT kind, undecided_count, oldest_at
FROM admin.v_review_backlog
ORDER BY oldest_at, kind;

-- name: 11-review-items
-- pgweb: title="11 Review items and applied decisions" host="*" user="admin_ro" mode="readonly"
SELECT workspace_id, id, kind, subject_record_id, payload_sha256, origin,
       group_key, priority, created_at, decision_label, decided_at
FROM admin.v_review_items
ORDER BY priority DESC, created_at, id
LIMIT 200;

-- name: 12-storage-totals
-- pgweb: title="12 Storage by retention source and state" host="*" user="admin_ro" mode="readonly"
-- Registered bytes are not a disk scan. Sum only state=present for current registered use.
-- Removed files retain provenance; dry-run cleanup does not change their state.
SELECT retention_class, source_id, source_key, state,
       count(*) AS file_count, sum(byte_count) AS byte_count,
       min(last_use) AS oldest_last_use, max(last_use) AS newest_last_use
FROM admin.v_storage
GROUP BY retention_class, source_id, source_key, state
ORDER BY retention_class, source_key, source_id, state;

-- name: 13-storage-files
-- pgweb: title="13 Registered files oldest use first" host="*" user="admin_ro" mode="readonly"
SELECT sha256, storage_key, artifact_class, media_type, byte_count, source_id,
       source_key, retention_class, durability, state, stored_at, last_use, source_artifact_sha
FROM admin.v_storage
ORDER BY last_use, sha256
LIMIT 200;

-- name: 14-documents
-- pgweb: title="14 Documents and retained originals" host="*" user="admin_ro" mode="readonly"
SELECT id, edition_id, artifact_sha, title, doc_type, issuer_label, languages,
       retention, display, rights_case
FROM admin.v_documents
ORDER BY id DESC
LIMIT 200;

-- name: 15-sources
-- pgweb: title="15 Registered sources" host="*" user="admin_ro" mode="readonly"
SELECT id, source_key, publisher_label, kind, home_url, licence_note, reuse_class, created_at
FROM admin.v_sources
ORDER BY source_key, id
LIMIT 200;

-- name: 16-host-budgets
-- pgweb: title="16 Host budgets and pauses" host="*" user="admin_ro" mode="readonly"
SELECT host_key, rate_per_min, burst, max_concurrent, tokens, running,
       paused_until, pause_reason, consecutive_failures, refilled_at, updated_at
FROM admin.v_host_budgets
ORDER BY host_key
LIMIT 200;

-- name: 17-document-quality
-- pgweb: title="17 Document numeric quality" host="*" user="admin_ro" mode="readonly"
SELECT * FROM admin.v_document_numeric_quality
ORDER BY reading_id, table_id, r, c LIMIT 200;
