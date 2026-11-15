-- pgweb: title="10 Review backlog by kind" host="*" user="admin_ro" mode="readonly"
-- Backlog follows S's definition: items without an applied decision, not a count of proposals.
SELECT kind, undecided_count, oldest_at
FROM admin.v_review_backlog
ORDER BY oldest_at, kind;
