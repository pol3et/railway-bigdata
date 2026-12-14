# Atomic widget versions (lane W)

`WidgetVersions(connection)` implements the workspace calls over C's closed schemas,
V's PostgreSQL executor, and S's scoped writers. It never fetches sources, changes
provider tables/functions, runs a model, or accepts arbitrary spec/SQL patches.

```python
from railway_engine.widgets.versions import WidgetVersions

widgets = WidgetVersions(connection)
reply = widgets.call("step_rescale", arguments, trusted_request_context)
# Other calls: render_widget, step_append, widget_annotate.
```

The connection needs the **existing** `rail_step_runner` and `rail_widget_writer`
privileges (an owner-provisioned login can inherit both). No direct business-table
SELECT/INSERT, superuser privilege or administrative reader is needed. Tests also
run with exactly that function-grant union. Host scope is C's complete
`RequestContext`; the model supplies only the matching `*.model.schema.json` args.
Chat requires run/call IDs and `turn_id == task_id`. Resumptions keep the task ID.
Direct creation uses `origin=template`; controls/undo use their matching origin
with null task, turn, run and call. Both task clocks must be resolved for writes.

Additional methods:

- `control(context, widget_id, kind="view"|"base_period", preset=..., base_period=...)`
  consumes C's ControlEdit fields; the unused value is null. Base edits target the
  displayed index, update its parameter and axis label, and commit one version.
- `undo(context, widget_id, scope="turn"|"call")` appends inverse operations.
- `read(context, widget_id, version=None)` returns a saved snapshot/execution.
- `events(context, widget_id, after_version=0)` replays stable commit/revert events.
- `explain(context, widget_id, version, row_id, column)` returns C's ExplainResult.

Each write opens a transaction, or a savepoint inside the caller's transaction.
**Commit the enclosing transaction before sending events.** A failure rolls back
all W result, lineage, widget and version writes. A successful response is
`{ok, version, spec, execution, handle, events}`; `version` is C's VersionEntry,
with `execution_id` mapped to S's `result_id`. TW owns compact model projection;
this internal response deliberately retains the complete execution. Refusals are
C's WidgetError. Database outages/programming failures propagate after rollback.

## Stored source handoff

Resolve source data through S's immutable handles, never through raw network
retrieval. The handle must contain C ExecutionRow objects in `output`, C Column
objects in `columns`, and successful/partial status. W reads **all** S pages.
The producing evidence tool supplies V's trusted catalogue metadata in the
existing free-form `render_tables` metadata object:

- `source_metadata`: V Source's `series_key`, `row_key`, `period_field`,
  `value_field`, `metric_id`, `definition_id`, `frequency`.
- `row_lineage`: complete C row lineage. If absent, W loads S's normalized edges;
  producers of derived results should always preserve the full lineage.
- `citations`: C CitationRef objects keyed by their evidence IDs when loaded.
- Optional `record_values`: original record ID → `{value,status,evidence_ids}`,
  needed when consuming a previously derived result. Raw value usages are filled
  from the input rows. W preserves these through subsequent executions.
- Optional `label` and `query_ref`: source label and original canonical ToolCall.
  Without query_ref, the descriptor records the actual handle projection call,
  rather than inventing an upstream query.

This is a persistence adapter for V's existing Source, not a second wire schema.
Numeric handles lacking catalogue metadata are refused. Nonnumeric passage and
record tables can use direct projection without statistical metadata. Evidence
metadata unavailable at explanation time yields an explicit refusal, never an
invented citation. Source content hashes are checked on every edit.

W saves the complete ExecutionResult (including every transitive step usage and
original timings) in `render_tables.execution`, alongside the source metadata,
citations, original values and request identity. The ordinary `output` is the
full row array. S's index receives one row-level (`output_column="*"`)
record/role edge per key, preferring the latest consuming step in execution order.
The complete execution remains the explanation authority. No lineage role is
collapsed or renamed; repeated step usages are preserved there.

## Replay and undo

`spec_hash` hashes sorted-key, compact UTF-8 JSON excluding `version`,
`parent_version` and `provenance` (which embeds its own hash and timestamps).
`data_hash` is V's value hash; `metadata_hash` hashes columns, coverage and complete
row lineage. Re-execution reproduces both hashes; elapsed durations are not content.
All snapshots remain immutable. Undo restores semantic content and writes new
version/execution provenance.

Replay starts at the saved v1 snapshot. `operations` is the complete primitive
diff; `coupled_updates` is its explanatory subset, **not** another patch batch.
`inverse_operations` reverses that diff. `apply_patches` is a replay helper, not a
public arbitrary-edit endpoint. Its JSON Pointer add behavior materializes missing
source-object parents because C's primitive values do not include a source union.

Request identity is scoped to workspace/conversation. Existing edit calls recover
their original response even after later commits. Creation has no widget ID yet:
W probes S's idempotent result writer inside an **always-rolled-back savepoint**,
then checks whether its returned handle survived. A surviving handle identifies
the committed widget; a tentative result leaves no row behind. This uses only S's
existing function grants. Creation, probe, and final publication are serialized
under a scoped transaction advisory lock. Changed retry payloads are refused.

Turn undo includes every call/resumption of the last task. Intervening edits from
another task/control are refused with `DEPENDENT_ITEMS`; call undo remains
available. W does not silently undo a control when turn scope was requested.
Undo of creation and undo-of-undo (redo), item revert and cascade remain deferred.

Events are durable projections of immutable version rows, with stable IDs
`w:<widget_id>:<version>` and `wr:<widget_version_id>`. Revert attribution and elapsed
time derive from stored commit timestamps, so replay is identical. ST persists
its own stream projection and delivers these only after commit; W adds no event
schema/table or background publisher.

## Cut and validation

Append, index-to-period, annotations, the view picker, base control, approved
chart reconfiguration and undo execute. Chart reconfiguration uses a checked
native source for complete country-list or period-range replacement. Append auto-position precedes value-changing steps.
Shown indices couple the measure, unit/axis label, reference line, parameter and
control. Missing/zero bases refuse without a head change; usable alternative
periods and unambiguous column repairs carry complete canonical calls.

The five views have deterministic direct field projection, without row selection,
aggregation or default step chains. A key number requires exactly one row.
Nonnumeric passage tables and statement-role/source comparisons are supported.
VW still owns the complete preset registry, browser renderers and chart adapter.

Verification (no credential files, no provider stand-ins):

```sh
uv sync --python 3.12 --frozen
RAIL_TEST_POSTGRES_PORT=55446 docker compose --env-file /dev/null \
  -f infra/containers/compose.test.yaml -p eng-w up -d --wait
./scripts/check W -q
uvx ruff check src/railway_engine/widgets/versions tests/engine/W
RAIL_TEST_POSTGRES_PORT=55446 docker compose --env-file /dev/null \
  -f infra/containers/compose.test.yaml -p eng-w down --volumes --remove-orphans
```

Tests use P's manifest runner with real DA/DB/DC/T/S migrations and V execution on
PostgreSQL 18. They cover the named eight acceptance cases, resumed tasks, exact
re-execution hashes, raw gaps/flags, full lineage, real permissions, full paging,
concurrent calls/creation, payload mismatch, and killed-publication rollback/retry.
They establish synthetic conformance, not live-source or browser integration.

Research: [Psycopg transaction/savepoint semantics](https://www.psycopg.org/psycopg3/docs/basic/transactions.html).
Local contracts/providers were read first; Ref was unavailable due to credits.
