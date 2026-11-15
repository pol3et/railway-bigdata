# T: time and canonical publication

These are synthetic conformance fixtures, not collected railway data. All tests
run against real DA, DB and DC migrations on PostgreSQL 18. No provider table is
replaced. `conftest.py` has an explicit ordered migration prefix in place of C/P's
production manifest runner; remove that test harness substitution at integration.
Role tests make transaction-local grants in place of S's forthcoming grant step.

## Run

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python pytest 'psycopg[binary]'
docker compose -p eng-t -f db/tests/T/compose.yaml up -d --wait
.venv/bin/python -B -m pytest -p no:cacheprovider -q tests/engine/T db/tests/T --tb=short
docker compose -p eng-t -f db/tests/T/compose.yaml down -v
```

The only host port is loopback 55420. The test database and concurrency-test clones
are dropped by fixtures; the final command removes the lane's volume and network.
No real credentials, downloaded datasets, hosted models or collectors are used.

## SQL/Python interface for the next lanes

`railway_engine.db.time.CanonicalWriter(connection)` uses an existing psycopg 3
connection; the caller owns its transaction. The Python package does not create
connections, commit, install schemas, or import the legacy runtime. P must include
psycopg 3 in its dependency lock; this lane does not own that lock. Numeric SQL
parameters inside JSON are decimal **strings**. The Python adapter converts
`Decimal`, UUID and date/time values, refuses floats/nonfinite decimals, and reads
observations as native `Decimal`, without a JSON float round trip.

| SQL API | Responsibility |
|---|---|
| `core.create_dataset(jsonb) -> uuid` | Dataset metadata; source must already exist. |
| `stats.create_series(jsonb) -> uuid` | Series metadata; generated frequency is not caller input. |
| `core.register_edition(jsonb) -> uuid` | Requires a successful matching-source fetch. Captured time comes from it; inherited/import/derived bases require explicit time. Same dataset, bytes and scope return the existing edition; unchanged fetches never create one. |
| `core.start_reading(edition_id, processor_key, processor_version, config_digest, role='primary', run_id=NULL, reason='initial') -> uuid` | Starts or returns the same input/config identity. Terminal readings never reopen. The registered processor's owner must match the caller role. |
| `core.publish_reading(reading_id, rows='{}') -> core.reading` | Publishes the entire batch atomically, including evidence, memberships and withdrawals. |
| `core.finish_reading(reading_id, status, counters='{}') -> core.reading` | Terminal `failed`/`abandoned`, with no canonical publication. |
| `doc.append_search(reading_id, rows) -> integer` | Appends only chunks, chunk passages and embeddings after document publication, per the wave-zero F contract. It never changes facts or clocks. |

Publication groups are optional arrays. Unknown groups/column names/generated
columns and caller-supplied envelope clocks are rejected. The database enforces
its typed columns and constraints; C remains the owner of shared/nested wire
schemas. Do not copy these examples into competing canonical schemas.

| Group | Owned write path / constraints |
|---|---|
| `evidence` | `raw.evidence`; registered artifact FK; no caller creation time. |
| `series` | `stats.series`, constrained to the reading's dataset. |
| `observations` | `stats.observation` and `stats.edition_observation`; one cell per series/period/reading. Period range and content digest are computed. Unchanged prior primary cells reuse the observation, with fresh membership/evidence. Raw lexeme/letters remain exact. |
| `records` | Envelopes plus `entity.entity`, `entity_name`, `entity_identifier`, `organisation`, `project`, `funding_record`, `contract`, `party_role`; `fact.statement`, `money_flow`, `claim`, `assertion`. Deferred `place`/`funding_programme` kinds are refused. |
| `assertion_evidence` | Links evidence to assertions in this publication; review decisions are outside T. |
| `documents`, `parse_runs`, `pages`, `passages`, `tables`, `table_cells`, `reader_cells` | Their matching `doc` tables (`tables` means `doc.doc_table`). IDs link parent-before-child groups; reading IDs are injected. Document bytes must match the edition. A failed cell rolls back the whole document publication. |
| `chunks`, `chunk_passages`, `chunk_embeddings` | Same parent-first inserts, also available through `doc.append_search`. Targets must share the reading; DB checks passage/document scope and offsets. |
| `scope_evidence_id`, `counters` | Optional scalar UUID and object, respectively. Scope evidence is mandatory when an actual withdrawal is emitted. Counters preserve source/parser flag-collection metadata. |

A record uses `{id?, kind, lineage_key, evidence_id, data}`. `data` contains only
typed-table fields, without `id`, envelope kind or clocks. Money's business `kind`
is retained; its envelope discriminator is DB's `record_kind`. Input record order
is dependency order (identity before names/facts). Identity rows are immutable
source anchors under DB's unique native-key constraint: callers reuse their IDs;
reparses append detail/fact rows rather than recreate a native identity. Documents
with a known issuer likewise reference an existing identity.

Example observation:

```json
{"series_id":"<uuid>","period_key":"2023","value_num":"2607",
 "value_raw":"2607","value_status":"observed","cell_flags":["break"],
 "flags":["b"],"evidence_id":"<uuid>"}
```

Lineage inputs for non-statistical records are dataset-local. The writer prefixes
the dataset UUID so different sources cannot collide; inference uses a processor
namespace and permits assertions only. Claim passages must belong to the edition;
primary facts cannot cite a shadow passage. A claimed verified quote must occur
exactly in the stored passage; N still owns its full extraction/quote policy.

## Time and withdrawal rules

- `core.readings_at(system_asof)` is the shared primary-reading selector. Shadow
  and editionless inference readings are stored but never primary answer data.
- `core.records_at(source_asof, system_asof, kind=NULL, basis='captured')` selects
  the latest record per kind/lineage, then removes tombstones. Observations use
  memberships instead: `stats.memberships_at(series_ids, D, R, basis)` retains
  absences; `stats.observations_at(...)` filters them **after** latest selection.
- Read functions are `STABLE`; defaults use the query's `statement_timestamp()`.
  A publisher takes one `clock_timestamp()` after acquiring the dataset lock.
  This avoids reversed publication order from transactions started earlier.
  Every record copies that same time and the edition's capture/basis.
- The lifecycle permits a single running-to-terminal transition. Private insert
  helpers execute as the no-login owner inside publication. The record trigger
  also requires that owner and the active publication context, restored on exit.
  An arbitrary caller-set context cannot grant table/function privileges. This
  supports savepoints and rejects late inserts even in the same transaction.
- Complete scopes are finite: `{"series_ids":["<uuid>"],"period_keys":["2023"]}`
  and/or `{"lineage_keys":["cost"]}`. Empty arrays mean no covered items. Unknown
  or absent coverage is never interpreted as the entire dataset. Complete input
  must fit that scope; missing prior cells get absent memberships and missing
  prior record lineages get tombstones. Partial/unknown input withdraws nothing.
- `publisher_dated` is an explicit query option; it never rewrites stored capture
  time. Observation results identify a missing-date fallback as `captured_fallback`.
  Inherited verification remains the importer's responsibility; the writer keeps
  the declared basis rather than silently promoting it.

## Permissions and integration

All functions are owned by `data_owner`, with no PUBLIC execute privilege and a
fixed `pg_catalog` search path. S should grant only the public APIs above, using:

- `acq_writer`: dataset/series/edition preparation, start/publish/finish; no document groups.
- `doc_writer`: start/publish/finish and append_search; no stats or identity writes.
- `view_owner`: time/read functions and their required table/read dependencies,
  including `core.source_time`; serving views/policy belong to S.

Never grant workers underscore helpers, lifecycle/record trigger functions, or
base-table mutation privileges. The processor owner check further narrows each
publication. S owns deployment grants; tests prove these boundaries with local
transactional grants, including real calls as acquisition and document roles.

The production manifest, shared C bindings, S views/grants, and live producers
remain separate integration work. No schema/lock/manifest owned by those lanes
was edited. No public tool's as-of support is claimed here.

## Review evidence

The seven plan-named tests are in `test_time.py`. Additional tests cover both
clock boundaries, exact numeric lexemes, membership reuse, shadows/inference,
raw missing codes, finite scopes, document/fact rollback, cross-edition quotes,
role isolation, append-only lifecycle, savepoints and a native Python round trip.
`test_transactions.py` uses separate committed sessions: it observes the second
publisher waiting on a real lock, checks invisible uncommitted data, then kills a
publisher and successfully retries the same reading with no partial effects.

Read-only documentation research: Ref returned “Not enough credits.” Fallback
sources were the official PostgreSQL 18 docs for
[SECURITY DEFINER and search paths](https://www.postgresql.org/docs/18/sql-createfunction.html)
and [row locking](https://www.postgresql.org/docs/18/explicit-locking.html).

## Integrated checks

Run `./scripts/check T` with `RAIL_TEST_DATABASE_URL` pointing to a disposable
PostgreSQL 18 server. The fixture uses P's checksummed runner and C's manifest
for the landed DA/DB/DC/T/S/G/R/J dependency set, including S's real grants.
There is no private filename prefix. Each database is dropped after the test.
