# rail-workspace (TW)

`WorkspaceTools(WidgetVersions(connection))` is the host boundary for five
model tools, in a stable order: `render_widget`, `step_rescale`, `step_append`,
`widget_annotate`, `widget_reconfigure`. Discovery uses C's actual closed model schemas. No arbitrary
SQL, spec/IR patches, evidence reads, Fetch, repair loop or autonomous retry is
provided. W owns mutation semantics, inverse patches, version storage and
idempotency; V/S supply execution and persistence unchanged.

```python
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.tools.workspace import WorkspaceTools

workspace = WorkspaceTools(WidgetVersions(connection))
summary = workspace.call(name, model_arguments, trusted_request_context)
full = workspace.read(trusted_request_context, widget_id, version)
```

A model call requires `origin=chat`, complete host run/call/task attribution,
`turn_id == task_id`, and both frozen clocks. Only flat C model arguments are
accepted; a context, identity, version, origin or time inside arguments is an
error, even when it equals the trusted value. The host authenticates workspace,
user and conversation before building C's context. This server does not infer
identity from model content or act as a login service.

A successful call returns C's compact ToolResult with a widget handle, identity,
version, preset, row count, series labels and diagnostics. No source text, rows,
spec or execution reaches the model. The entire summary is bounded to 2,000 UTF-8
bytes; abbreviated metadata gets a limitation. Full data remains in W's stored
snapshot. Guard errors pass through unchanged, including repairs and ask options.
The host counts repairs and decides whether to retry. Reuse the **same complete
context and arguments** after a lost response; changed identity/payload is a new
request or a refusal, never an implicit substitution of the latest head.

TW adds an outer transaction around execution, real VW materialization and compact projection. Projection or VW guard
failure cannot commit a widget. An enclosing caller must commit before emitting
anything. The HTTP provider owns this boundary and returns only after commit;
commit/connection failures return a generic transport error without driver text.
Use the existing `rail_step_runner` + `rail_widget_writer` privilege union. No
canonical-table SELECT or new grant is needed.

## Private HTTP

P's fixed loader and existing Compose command reach:

```sh
python -m railway_engine tools.workspace serve --host 0.0.0.0 --port 8002
python -m railway_engine tools.workspace health
```

`serve` requires `RAIL_WORKSPACE_DATABASE_URL` supplied by the owner environment.
It never loads environment/credential files. Default CLI bind is loopback; Compose
uses its private service network. Do not publish port 8002. The API/agent host is
the only trusted client. Every browser `Origin` is refused, including null.
The host must never forward caller/model `_meta` into this trusted transport.

`POST /mcp` implements stateless MCP revision **2025-11-25**. Initialize and verify
that revision before operations. Send `MCP-Protocol-Version: 2025-11-25` on
subsequent requests, `Content-Type: application/json`, and
`Accept: application/json, text/event-stream`. JSON responses are used; `GET /mcp`
returns 405 because this server offers no independent SSE feed. No session store,
client reconnect worker or background tasks are created. Requests are bounded to
64 KiB; duplicate JSON keys and non-JSON constants are refused.

The host constructs a call after validating its allowed-tool set:

```json
{
  "jsonrpc": "2.0", "id": 1, "method": "tools/call",
  "params": {
    "name": "render_widget",
    "arguments": {"handle": "h_from_evidence", "preset": "line", "title": null},
    "_meta": {"railway/context": "REPLACE_WITH_CANONICAL_REQUEST_CONTEXT_OBJECT"}
  }
}
```

The placeholder is deliberately invalid: the real context is C's complete object,
never a string. This `_meta` key is host transport metadata; it is absent from
model schemas. Result `structuredContent` and JSON text contain the same compact
payload; `isError` marks a guard refusal. Protocol errors remain JSON-RPC errors.
SQL/lock timeouts return `TIMEOUT`; no retry occurs. SQL statements and lock waits
are limited to three seconds. Those settings are not a measured full-call latency.

## User-only surface for ST

`WorkspaceTools.control(context, widget_id, kind, preset, base_period)` and
`undo(context, widget_id, scope)` return W's complete response. Their private HTTP
counterparts are `POST /user/edits` and `POST /user/undo`. Bodies are **exactly** C's
`Widget.ControlEdit` and `Widget.Undo` objects, including the trusted `context`.
These are server-to-server endpoints, not public browser routes. ST owns public
`/api/widgets/{id}/edits` and `/api/widgets/{id}/undo`, authentication, request IDs,
stream persistence and delivery. Direct actions use `origin=control` or `undo`,
null run/call/task/turn, and a host-supplied base version/idempotency key.

Neither route is discoverable/callable as an MCP tool or included in a prompt.
Only view/base controls and call/turn undo execute. W's deferred redo, restore,
item/cascade edits and undo-of-creation remain deferred. `read` is host-only and
returns the complete saved snapshot for stream composition; it does not fetch
or read canonical source evidence. W's events must be delivered after commit.

Successful full replies add `presentation`, the real VW `materialize_snapshot`
packet: `view`, `render_tables`, `cells`, `render_hash`, `layout_hints` and
`allowed_presets`. ST uses that packet as one coherent projection: copy the
saved spec with `view=packet.view`, pass `renderTables`/`cells` from the packet,
map layout hint keys to C's camelCase stream fields, and retain the saved IDs.
U's mount is `rendererHost` in `WorkspaceProvider`; Z owns final wiring. Neither
TW nor the materializer changes W's saved spec, hashes or version history.

VW's stricter preset guards run **inside** the write transaction. A sparse line,
a two-period line, an oversized bar or an incompatible picker choice refuses
without publishing a version. Synthetic fixtures carry explicit missing rows
for the whole native-period grid. `auto` is resolved by VW over the immutable
input before W, so a short series becomes a table. W stores that effective
canonical preset; semantically equivalent auto/concrete choices share replay.
A nonnumeric role comparison fills its subject label in the presentation copy.
Single-period views omit the optional span summary because V requires distinct
endpoints. These are TW composition decisions; no W/V/VW files were changed.
Established `cell_metadata` comes only from the pinned input handles. Missing
coverage/uncertainty refuses; no source facts or numerical metadata are invented.

Health checks the running HTTP service, a real database connection and the S
reader function. The CLI probes that endpoint and cannot claim healthy from
imports alone. No credentials or driver messages appear in health errors.

## Verification

Only TW suites are run. Tests use real C schemas, P's manifest migration runner,
T/S publications, V execution and W transactions. Synthetic rows are labelled;
they are not source captures, golden answers or course evidence.

```sh
uv sync --python 3.12 --frozen
RAIL_TEST_POSTGRES_PORT=55453 docker compose --env-file /dev/null \
  -f infra/containers/compose.test.yaml -p eng-tw up -d --wait
./scripts/check TW -q
uvx ruff check src/railway_engine/tools/workspace tests/engine/TW
RAIL_TEST_POSTGRES_PORT=55453 docker compose --env-file /dev/null \
  -f infra/containers/compose.test.yaml -p eng-tw down --volumes --remove-orphans
```

The plan's `python -m railway_engine tools conformance --server rail-workspace`
is a future shared command outside TW's owned directory; acceptance uses the
existing scoped check. Full API/agent/browser composition belongs to ST/RR/Z.

Research, after local contracts/providers: [MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools),
[Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports),
[lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle),
[Psycopg transactions](https://www.psycopg.org/psycopg3/docs/basic/transactions.html).
Ref was unavailable because its credits were exhausted. No hosted models were used.

## Approved chart changes

`widget_reconfigure` proposes a chart type (`kind=view`), complete country list
(`kind=series`) or period range (`kind=period`). View changes reuse the direct
view control transform and renderer validation. Country/range changes require
a native `stats_query` result from the current frozen task, with the saved
measure, binding, definition, unit and frequency. The complete requested grid,
original citations and value lineage are checked before a proposal is saved.
The query replaces native sources and their append steps; arithmetic steps
remain and are re-executed. Missing index bases and row-specific annotations
refuse the change. No values are estimated or fetched from an unheld source.

The agent receives `APPROVAL_REQUIRED`; the widget stays unchanged. Only the
local-user decision endpoint can accept the frozen before/after preview.
Acceptance creates one version; rejection leaves the head unchanged. Repeated
acceptance is idempotent, stale heads refuse, and inverse patches restore the
previous sources, view and values. Direct controls remain user-only.

A checked cell, point, row, series or range can identify its saved widget for
a typed chart operation. Arithmetic and annotations still require a whole-widget
selection. The model chooses the operation; the host does not parse the question.
Previews show full country/range summaries beside bounded exact-value samples.
The additive function migration `0054a_chart_edit_approval.sql` admits the new
proposal kind without adding a table or granting agents decision rights.
