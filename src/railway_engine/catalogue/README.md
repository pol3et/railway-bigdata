# Checkpoint catalogue (lane K)

`0021a_catalogue_reference.sql` is reserved by the existing C manifest. It creates
reference source/dataset identities (reusing A identities where present), seeds
six **proposed** bindings and their reference graph, and adds the bounded,
read-only `catalog.read_reference(system_asof, source_asof)` port. It creates no
business table, capture, edition, observation, project or human acceptance.

The two metrics are `rail.passenger_km` (MIO_PKM) and `rail.passengers` (THS_PAS).
Each has annual Eurostat, native quarterly Eurostat and national interurban KSH
bindings. KSH passengers are natively MIO_PAS; conversion to THS_PAS is exactly
1000. The annual, detailed quarterly and national interurban populations are
separate comparability classes for each metric. Only annual/quarterly native
series are selectable; there are no roll-ups or publisher-agreement claims.

## Owner acceptance

Run A collection first, then validate with the read-only administrative login:

```sh
python -m railway_engine catalogue validate
```

This reads `RAIL_ADMIN_RO_DATABASE_URL`. It fails if a binding does not resolve
published native series, dimensions, population, unit and exact scale, or the
reference graph differs from `config/catalogue/reference.json`. Validation does
not approve anything. `accepted_bindings: 0` after a successful validation means
the graph is ready for the project lead to inspect, but remains hidden.

The project lead records acceptance through the audited command (the browser is
read-only). Supply the existing active admin user/workspace UUIDs and a fresh
request UUID. The deployment-owned migrator connection is required through
`RAIL_MIGRATOR_DATABASE_URL`; no credentials are read from files.

```sh
python -m railway_engine catalogue accept \
  --actor-id "$RAIL_USER_ID" --workspace-id "$RAIL_WORKSPACE_ID" \
  --request-id '<UUID>' --reason '<reviewed source definitions and units>'
```

The command validates, takes a transaction lock, appends one coherent accepted
version of the curated graph, and inserts `ops.admin_action(action=catalogue.accept)`
with actor, request, reference digest, reason and accepted IDs. Proposed rows are
preserved. Exact retries return the original receipt; payload reuse fails. New
requests on an already accepted graph add only an audit receipt. Acceptance uses
the database wall clock, rather than the start of a possibly long transaction.
Retirement or changed definitions require a separate reviewed proposal; this
checkpoint command cannot approve arbitrary edits or retirements.

## Runtime consumers (TE/RR)

```python
from railway_engine.catalogue import Catalogue

catalogue = Catalogue.from_connection(
    db, system_asof=task_system_time, source_asof=task_source_time
)
entries = catalogue.search(query="passenger traffic Hungary", kind="metrics")
choice = catalogue.select_binding(
    "rail.passenger_km", ["HU", "AT"], "A", "2010", "2023", binding_id=None
)
project = catalogue.resolve_project_alias("Koralmbahn")
```

Use a `rail_catalog_reader` or `rail_stats_reader` connection. No base-table SELECT
or mutation privilege is granted by K. The SQL port is a fixed SECURITY DEFINER
function with a pinned search path. Latest version/status wins before filtering;
retired or proposed revisions never resurrect older accepted rows. The graph
includes accepted metrics, semantics, policies/rules, terms, native series,
published-primary coverage cells and published project-name matches. At 50,001
observations the Python consumer explicitly refuses the snapshot instead of
serving truncated coverage. The checkpoint corpus is below that bound.

`search` accepts all C `catalog_search` argument names; optional keys default to
their null/empty cut values for internal Python callers. TE owns canonical wire
validation, result handles and the eight-row/token preview. Public `as_of` is
null-only; only the host supplies the two trusted clocks to `from_connection`.
Dimension-table requests return `DIMENSIONS_UNAVAILABLE`; binding dimension maps
remain available. Keyword matching is Unicode-normalized and multilingual;
embeddings are not fabricated and their absence is returned in limitations.
Pagination cursors are bound to the request and result snapshot.

`select_binding` returns one binding, a reason, unit/conversion, coverage,
population/definition notes and related bindings. The default uses the policy's
native comparable class, covers every requested geography, and ranks by requested
non-missing cells, history, EU preference for cross-country comparisons and policy
order. It never fills an annual hole with national or quarterly observations.
Explicit named bindings preserve unavailable geographies as `not_covered`.
`CatalogueError.code` supplies typed refusals, including `AMBIGUOUS_PRIMARY`.

For a fixed stats-query compiler, `catalogue.bindings[binding_key]` retains trusted
`dataset_id`, `native_filter`, `dimension_map`, version IDs and conversion data;
`catalogue.semantics` retains the accepted numerical semantics. Do not treat these
internal objects as model SQL. K performs no value calculation or result write.

Coverage counts a zero as observed, preserves `suppressed` and other missing
reasons, and excludes `not_applicable` from gap counts. The measured extracts have
HU annual passenger-km suppressed in 2015–2023, then available again in 2024–2025.
Search reports the current span plus explicit gap counts; it does not claim that
the whole interval is complete. No nearest-year substitution is performed.

Project aliases map exact normalized curated phrases to existing published
`entity.entity_name` rows whose entity type is `project`. There is no fabricated
project UUID, fuzzy grant link, or automatic acceptance of a funding assertion.
Multiple projects return `ambiguous`; no project returns `unavailable`. B's
CINEA identities are funding records, not projects, and are intentionally not
promoted to project aliases. I/E supply actual project identity/name publication.

## Verification and research

`./scripts/check K -q --basetemp=<home>/.cache/agents/pytest/eng-k` runs the
Python and PostgreSQL tests with real C/P/DA/DB/DC/T/S/G/R/J/H providers. Use the
shared `infra/containers/compose.test.yaml`, project `eng-k`,
`RAIL_TEST_POSTGRES_PORT=55454`; only loopback PostgreSQL is exposed. The test URL
may be supplied in `RAIL_TEST_DATABASE_URL`. All databases are uniquely named and
dropped. Publisher fixture excerpts in `tests/fixtures/K` include origin hashes,
selection rules and capture time. Synthetic identities are explicitly test-only.
No provider stand-ins are present and no live collection is required by K.

Local research: plan wave-zero/K, data-model 3.8/7.1(6), acquisition 2.4/3.7,
runtime 3.4.5/3.5.2, integration i-w2 notes and A's current parser/writer metadata.
Ref returned "Not enough credits". SQL behavior was checked against official
[PostgreSQL SELECT](https://www.postgresql.org/docs/18/sql-select.html) and
[CREATE FUNCTION](https://www.postgresql.org/docs/18/sql-createfunction.html)
documentation and exercised on the pinned PostgreSQL 18 image.
