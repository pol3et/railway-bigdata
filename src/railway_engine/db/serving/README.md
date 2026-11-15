# Scoped serving API

`ServingStore(connection)` delegates to named SQL functions and never commits or
changes roles. The caller supplies a connection under the required capability role
and a trusted RequestContext. Use one surrounding transaction to save an execution
result, its lineage and the corresponding widget version; a stale base must roll back
that whole transaction. Do not catch a stale-base error and commit the result alone.

| Functions | Role |
|---|---|
| `save_result(context, payload, lineage)` | `rail_result_writer`, `rail_step_runner` |
| `read_result(context, handle, offset=0, limit=10000)`, `result_lineage` | `rail_result_reader`, `rail_step_runner` |
| `create_widget`, `append_widget_version(context, widget_id, base_version, payload)` | `rail_widget_writer` |
| `read_widget(context, widget_id, version=null)` | widget/result readers, `app_rw` |
| `create_report`, `save_report_version(context, report_id, base_version, payload, items)`, `read_report` | `app_rw` |
| `create_conversation` | `app_rw`, `rail_agent_writer` |
| `append_user_message` | `app_rw` |
| `append_message`, `start_run`, `finish_run`, `record_tool_call`, `record_signal` | `rail_agent_writer` |
| `record_feedback` | `app_rw` |
| `request_fetch(context, link_id, request_id, reason)`, `fetch_status` | `app_rw`, `rail_fetch_requester` |

SQL functions are in `serve`, `conv`, or `acq` as appropriate. Argument envelopes
follow the corresponding table's writable fields. Scope, actor IDs, clocks, hashes,
sequences and version parents are injected/derived by the function and cannot be
overridden in the payload. `save_result` returns `{id,handle}`; other writers return
stored row JSON except create functions, which return UUIDs. Widget payloads carry
`edit_id`, actor/summary, immutable spec/hash/version-envelope fields and optional
`result_id`. Report items carry exact `widget_id` + `widget_version`, layout/settings.
User messages require `role=user`, `parts`, `client_request_id`. Run start requires
`task_id` in context plus trigger/request/profile/version fields in its payload.

Retries must keep the same idempotency key and payload. Result identity uses the
host key scoped to workspace/conversation; handles use independent random 128-bit
IDs. Widget retry identity is edit ID or tool-call ID. Exact comparisons normalize
SQL timestamps/UUIDs but preserve JSON array order. No stale retry silently replaces
content. Reports use optimistic base-version appends, not an inferred browser head.

`read_result` returns frozen metadata plus `data`, `page_count`, `row_count`,
`next_offset` and `complete`. Its byte cap covers the row-data portion. An individual
row larger than 2 MiB raises an explicit limit error; nothing is silently dropped.
The evidence tool owns the separate compact-preview/wire-token projection.

Tool-call audit rows are finalized attempts, as DC's table requires. Callers can
assign their UUID in RequestContext when recording the attempt and then attach
results/versions to that ID in the same transaction. No fake “running” tool status
is invented. Model ledger calls and review decisions belong to G/H.

`admin.revoke_handle` and `admin.trash_conversation` require `admin_ops`, an active
admin user, a request UUID and a reason. They log atomically. They never purge data.

Closed domain schemas come from C. This package is only the typed storage boundary;
W validates widget operations/grammar and the runtime validates stream/answer/tool
payloads before calling these functions. Tests under `db/tests/S` exercise actual
PostgreSQL behavior and the Python adapter, not mocked database responses.
