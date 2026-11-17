# Lane V calculations

Ask arithmetic adds `geo_difference`, `ratio`, `share`, `cagr`, `window`,
`roll_up`, `filter`, `sort`, and `aggregate` through
`execute_operation(..., facts=ArithmeticFacts)` or `arithmetic.run(...)`.
The latter returns a `Source` so transformed keys, frequency, group proofs and
fixed caveats survive composition. Every input has trusted publisher, binding and
dataset identities; the executor rechecks host facts against the resolved source.
The widget Step/Analyze surfaces retain their existing operations.

`geo_difference` subtracts two named countries at one period and uses
`(geo_left, geo_right, period)` keys. A ratio aligns periods and countries, or
names both countries. The current unit rule requires equal native units/scales;
reviewed cross-dimension ratios remain blocked pending the rule owner's unit
admission and reviewed output semantics. Shares require a native member and its
publisher's aggregate from the same binding, with frozen membership; a computed
country total can never be a denominator.

Windows require every trailing native period. Summed windows and quarterly to
annual roll-ups require additive flows; roll-ups require all four quarters.
CAGR uses positive endpoints and rejects breaks, with numeric exponentiation and
an explicit approximation/12-place rounding caveat. Reporting-country median,
mean, min, max and count retain expected/observed membership and the two-thirds
display floor. Empty populations stay empty, including count. Country sums
remain representable for checked repairs and never execute.

Fixed rational SQL uses quotient/remainder rounding once at twelve decimal
places, half away from zero. Independent Fraction/Decimal replay admits derived
values, dependency sets, statuses, flags and caveats before presentation. Frozen
`SourceShape` and `calculations_sha256` join Pipeline identity; stale arithmetic
definitions are rejected before execution. Sort order, pair/scalar keys, annual
frequency and caveats are persisted with derived handles.

`Executor(connection)` consumes **resolved, complete immutable handles**, supplied as
`Source` objects. It reads no canonical tables and writes no result or widget versions.
The connection must be PostgreSQL 18, normally S's `rail_step_runner` role (TEMP plus
scoped result APIs). The caller owns it and any surrounding transaction. Templates
create/drop connection-local temporary tables, restore the statement timeout, and
never commit the caller's transaction. No migration is added.

## Consumer API

- `execute(spec_steps, sources, params=None)` returns C's exact `ExecutionResult`:
  `table`, `columns`, `row_lineage`, `diagnostics`, `coverage`, `executor_version`,
  `durations_ms`. Pass full frozen `WidgetStep` objects. Only `append` and
  `rescale(method="index_base", basis="period")` execute. Disabled steps have no
  effect. `source_id` continues that source's chain; a previous step ID can also
  name its output. IDs must be unique. The last enabled output is returned. An
  empty chain requires one source. Additional executor params are unsupported.
- `run_op(name, [Source, ...], params)` returns `(table, row_lineage, diagnostics)`.
  Names are `append`, `rescale.index_base`, `change.diff`, `change.pct`,
  `select_point`, `rank`, and `top_n`. Widget
  operations accept their full Step; changes accept full AnalyzeArguments plus
  `id` for the consuming step. Refused span series appear in diagnostics. This
  lower-level numerical port does not create tool definitions.
- `execute_operation(name, source, params)` returns an `ExecutionResult` with
  columns and `cell_lineage[row_id][column]` in addition to row lineage. Append
  accepts two Sources as a list; every other operation accepts one. Existing
  operations keep their full parameter objects. New operations take a bounded
  `id` plus `period` for `select_point`, `order` (`asc`/`desc`, default `desc`)
  for `rank`, or positive integer `n` for `top_n`. Rank and top_n accept an
  optional decimal `field` (default the source measure); rank accepts an `as`
  output name (default `rank`). All new operations work without a database.
  Continue using `source.with_result(result)`, supplying `value_field` after
  index or change operations. Rank preserves the original metric value field;
  a following top_n should use `field="rank", order="asc"` to preserve ranking.
  Refused change series remain diagnostics for the Pipeline layer to materialize.
- `analyze(source, arguments)` accepts C's full `AnalyzeArguments`; only span
  `difference`/`percent_change` work. Returns recipe, formula, rows with
  `input_row_ids` and unioned `evidence_ids`, per-series refusals, rounding,
  transitive row lineage and diagnostics. TE resolves and authorizes `handle`
  before calling; the object passed here must be that handle's full table.
- `summary(source, from_period=..., to_period=...)` returns first/last **requested
  endpoints**, counts by value status, observed/expected/missing counts and the
  exact same two analyze results. Missing endpoints stay null; no nearest period
  is substituted. Expected counts enumerate native periods in the requested span,
  excluding explicit `not_applicable`/`outside_span` cells.
- `result_hashes(execution)` returns `value_hash`, `lineage_hash`, `output_hash`.
  Hashes use sorted-key UTF-8 compact JSON. The value hash covers complete rows
  (including cells/evidence), the output hash covers every field except elapsed
  durations. Source row order is significant. Publisher decimal scale is preserved;
  calculated strings omit redundant trailing zeros.

`select_point` selects the exact native period and preserves existing missing
reasons. A series with no row at that period gets an explicit `not_observed` cell
with empty numeric provenance; no nearest value is substituted. Rank and top_n
require at most 40 comparable series, each with one row at the same period.
Ranks use exact Decimal comparisons, competition ties (`1, 1, 3`), and stable
series-key ordering for tied rows. Missing cells remain unranked. Every rank
depends on the complete nonmissing population, so its cell lineage retains every
compared input and its status is the weakest population status. Native value
cells retain their original lineage and status. Top_n keeps exactly n available
rows, breaking ties by series key, and preserves already computed ranks and
their complete population lineage. Partial groups cannot enter either ordering
operation. No country matching or natural-language interpretation occurs here.

`Source` holds C's `table` (ExecutionRow), `columns` (Column), `row_lineage`, and
trusted metadata `series_key`, `row_key`, `period_field`, `value_field`, `metric_id`,
`definition_id`, `frequency` (`A`, `Q`, `M`). These metadata describe the whole
compatible result; do not put multiple incompatible bindings into one Source.
Every declared decimal column needs a C Value cell and identical `values` scalar.
Every row has an explicit lineage entry; values require original record UUIDs.
Preserve publisher/source identity as a declared `source_id` column when loading
handles; append preserves all supplied columns, raw flags and lineage unchanged.
`source.with_result(execution, value_field="indexed")` continues a materialized
chain with its catalogue metadata and optional per-cell lineage. Old row-only
handles remain supported; new rich executions adapt their row lineage to cells.
Cell lineage must cover every cell, numeric cells must have record lineage, and
every cell edge must also appear in the row lineage. Public column metadata is never expanded with
private fields. Runtime validation uses C's canonical schemas mounted by P at
`/app/contracts` (editable repository installs use their own `contracts/`).

## Numerical and refusal rules

Operands/parameters are decimal strings throughout COPY/binding/transport. SQL
`numeric` computes exact subtraction and multiplication. Division is rounded once
at twelve places, half away from zero, using exact `div`/`mod` and multiplication
by `0.000000000001`. This avoids rounding an intermediate quotient onto a tie.
The database-driver result must be finite `Decimal`; floats (including a driver
configured to coerce NUMERIC), nonfinite values and overflow of C's 256-character
transport bound raise `DECIMAL_COERCION`. Coverage fractions use the same rounding;
the floor remains the exact literal `2/3`, never its rounded presentation.

Append checks observation-key/row-ID uniqueness, all five required catalogue/unit
properties, scale, currency, adjustment, roll-up semantics and derived base. No
conversion or publisher splicing occurs. Index requires the exact nonzero base in
every series and refuses the whole edit otherwise (PD-R). Existing gaps retain
all their original cell fields. Value status is the weakest input status; raw
letters are unioned, `derived` is added, and breaks across the interval are carried
with selection-context evidence. Mixed statuses emit a warning. Partial indices
are refused because matched-member aggregate calculation is deferred; span partial
endpoints are refused per series. No means or deferred widget methods are exposed.
An unresolved `average`/`mean` field returns `AMBIGUOUS_AVERAGE`; the calling tool
host/router supplies the user-facing choice using authorized catalogue bindings.
V cannot invent a complete alternative tool call without that scope.

Errors are `CalculationError` with `.code` and `.as_dict()` in C's WidgetError
shape. SQL cancellation maps to `TIMEOUT`; the database statement limit is five
seconds. The enclosing host must also enforce its full handler deadline. Bound
row data never enter SQL identifiers or operator expressions. Input/output limits
are 50,000 rows and C's field/lineage bounds. Coverage counts are complete within
the supplied span; member lists are bounded previews (256), scopes are stable
hashes of series keys, and the schema permits at most 1,000 coverage scopes.

## Lineage handoff to W/S

Executions retain distinct `(record_id, role, step_id, decision_id)` usages, including
ancestor uses. Input records are never replaced with synthetic derived-record IDs.
W owns persistence and explanation. S's `serve.result_input` key does **not** include
`step_id`: it cannot store several step usages for the same output row/column,
record and role. Keep the complete execution lineage for explanation and project
one record/role edge per S key when writing the normalized index, choosing the
relevant consuming step. This is an integration constraint, not a reason to edit
S's migration or discard transitive usages in V. V performs no widget-version write.

## Verification

From this worktree, without any credential file:

```sh
uv sync --python 3.12 --frozen
RAIL_TEST_POSTGRES_PORT=55441 docker compose --env-file /dev/null \
  -f infra/containers/compose.test.yaml -p eng-v up -d --wait
./scripts/check V -q
uvx ruff check src/railway_engine/calculations tests/engine/V
RAIL_TEST_POSTGRES_PORT=55441 docker compose --env-file /dev/null \
  -f infra/containers/compose.test.yaml -p eng-v down --volumes --remove-orphans
```

Optional `RAIL_TEST_DATABASE_URL` selects another disposable PostgreSQL 18 server.
Tests use P's `migrated_test_database` with real DA/DB/DC/T/S manifest entries; no
provider or migration-prefix stand-ins. T/S's own test files remain untouched.

Tests adapt spike hand oracles 02/13/14/15/24/25/38 to C's decimal-string shapes and
PD-R, exercise C's 28-row statistics fixture, and cover exact large-number
subtraction/index, signed rounding ties, both sides of a tie, unsafe driver
coercion, native subannual spans, transaction rollback and actual timeout cleanup.
These are synthetic/conformance checks, not new publisher captures or course data.

Research: [PostgreSQL 18 numeric types](https://www.postgresql.org/docs/18/datatype-numeric.html)
and [numeric operators, div/mod and rounding](https://www.postgresql.org/docs/18/functions-math.html).
Ref had no credits; official docs were located through DDG and read directly.
