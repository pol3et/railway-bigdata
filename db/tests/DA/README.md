# DA foundation SQL checks

These tests execute migrations and SQL assertions against a disposable PostgreSQL
18 database with vector support. All inserted source/model data is synthetic.
No collector or model call runs. Use the shared disposable Compose server and
set `RAIL_TEST_DATABASE_URL` (loopback port 55430 by default). `pg_dump` runs inside
that container; set `COMPOSE_PROJECT_NAME` if using another project.

```sh
uv sync --frozen
docker compose --env-file /dev/null -p eng-int -f infra/containers/compose.test.yaml up -d --wait
RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres ./scripts/check DA
# After all integration checks:
docker compose --env-file /dev/null -p eng-int -f infra/containers/compose.test.yaml down -v
```

The six named acceptance tests plus queue-attribution and preference regressions
are in `test_foundation.py`; assertions live in the adjacent SQL files. The empty
database test applies the seven-file prefix, saves schema and every table's rows,
applies it again through the version table, then compares both snapshots. Every
test database is dropped, including on failure. Always run Compose cleanup.

## Integration notes

- `apply_prefix()` delegates to P's `migrate(..., owners={"DA"})`, which reads
  C's manifest and records checksums in `rail_migrations.applied`. The typed-key
  test additionally applies DB through the same runner and uses `entity.entity`.
  No migration/version or typed-table stand-in remains.
- Extension and role bootstrap requires a deployment connection able to install
  extensions and create roles. Subsequent DDL explicitly uses `data_owner`.
  Runtime privileges remain denied until S's `0019_grants.sql`; this includes
  the eventual `rail_step_runner` TEMP grant. No credentials are provisioned.
- `COMMENT ON EXTENSION vector` is the durable JSON migration probe note.
  `obj_description(oid,'pg_extension')` from `pg_extension` exposes its
  `keyword_engine`, optional-extension outcome and four language smoke results.
  BM25 is selected only after successful index creation, correct query results
  and an index-using query plan for English, German, Hungarian and simple.
- `queue_key` on processor/run is separate from `lane` (PD-D). Run request IDs,
  queue and scope are immutable. Queue execution and event publication belong
  to J. Domain JSON is checked as object/array here; closed payload, selector,
  event and writer schemas are enforced by their C/J/T/S/R consumers before
  their privileged writes. No foundation runtime role has direct table access.
- T's `0017a/0018a` owns publication, clock derivation, the record insert trigger
  and the controlled reading lifecycle exception to the append-only guard.
  S owns logged admin exceptions (for example changing job enablement), grants
  and read views. G owns ledger functions. R's `0018e` adds artifact source and
  lifecycle fields. DC's `0016` adds the documented core/conv deferred keys.

Primary references checked during implementation:
[PostgreSQL default privileges](https://www.postgresql.org/docs/18/sql-alterdefaultprivileges.html),
[role attributes](https://www.postgresql.org/docs/18/role-attributes.html),
[pg_textsearch index/query API](https://github.com/timescale/pg_textsearch/blob/main/README.md),
[pgvector image](https://github.com/pgvector/pgvector).
