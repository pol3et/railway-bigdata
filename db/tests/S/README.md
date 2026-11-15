# Lane S verification and integration notes

Only synthetic data are used. The 28-cell fixture verifies the annual grid shape and
missing markers; its intermediate values are deliberately synthetic, not course evidence.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python pytest 'psycopg[binary]'
docker compose -p eng-s -f db/tests/S/compose.yaml up -d --wait
.venv/bin/python -m pytest -q db/tests/S --tb=short
docker compose -p eng-s -f db/tests/S/compose.yaml down -v
```

The harness creates and removes a database per session, applies the explicit frozen
migration prefix, and executes SQL through real role boundaries. It does not inspect
credentials or use ambient database URLs. Only loopback port 55421 is published.
The T dependency is merged; the temporary time stand-in and its flag were removed.
Fixtures now publish records using T's real APIs under S's deployed grants.
C/P's production migration manifest/runner is not supplied by this lane. Deployment
bootstrap needs role-administration privileges for connection limits/settings in 0019,
just as the foundation bootstrap needs them for role creation. Runtime connections
never get those privileges.

## Review matrix

| Boundary | Executed behavior |
|---|---|
| Handles | Workspace + conversation checked, revoked handles refused, no expiry, exact retry identity |
| Results | Up to 50,000 stored rows, pages up to 10,000 rows / 2 MiB, explicit continuation, hashes computed in SQL |
| Lineage | Atomic with result; all PD-H roles retained; link decision must be the accepted decision at stored system time |
| Widgets | Parent lock serializes appends; stale base has no effect; exact duplicate edit/call returns its original version |
| Reports | Exact widget/version FKs; immutable layout/settings snapshots; failed item rolls back the entire version |
| Turns | Message request deduplication, one row per tool attempt, controlled running-to-terminal transition |
| Feedback | Append-only clicks/clears, message/part/version target validation, scoped shown-version pins |
| Fetch | Registered link only, immutable request identity, root + queued event atomic, explicit unavailable processor refusal |
| Readers | Accepted time surfaces; readers cannot SELECT base tables; non-login view owner cannot write |
| Admin | Read-only views/base tables; separately logged revoke/trash capabilities; no purge before grading |
| Permissions | Fixed definer search paths, no PUBLIC execution, private helpers denied, only step runner gets TEMP |

Scope is the trusted host RequestContext, not a database-authenticated tenant identity.
This implements the MVP's host-enforced scope model (M 3.10/9); passing a forged entire
host context is not a supported isolation boundary. The model never controls scope.

Result rows, widget grammar, stream parts, and tool-specific arguments are opaque
versioned domain payloads: their complete canonical JSON schemas are owned by C and
validated by the producing tool/runtime. S rejects unknown writer-envelope keys,
checks typed columns, ownership references, immutable versions and page boundaries.
S does not publish a competing copy of those shared schemas.

An artifact-backed result returns its registered hash and an explicit
`artifact_read_required` limitation. The storage adapter owns byte reading; SQL never
pretends that the external bytes were loaded. Inline results reopen without recomputation.

Decisions: PD-H's role union was missing from the DC table check, so S's own migration
adds it without editing DC's migration. Direct SELECT on result tables is replaced by
scoped `serve.read_result` / `serve.result_lineage` functions. `admin.v_tables.last_write`
is NULL: PostgreSQL does not record an exact last-write timestamp per table. Counts in
that view are explicitly estimates. `v_signal_rates` exposes counts/affected runs,
not an invented quality metric. `admin.v_storage` remains owned by R.

Research: local frozen PLAN/M/rulings and provider reports first. Ref search returned
“Not enough credits”. Official PostgreSQL 18 documentation fallback:
- https://www.postgresql.org/docs/18/sql-createfunction.html (definer search paths and grants)
- https://www.postgresql.org/docs/18/sql-createview.html (view ownership and function privileges)

Self-review only: the lane instructions prohibit sub-agents.

## Integrated checks

Run `./scripts/check S` with `RAIL_TEST_DATABASE_URL` pointing to a disposable
PostgreSQL 18 server. The fixture uses P's checksummed runner and C's manifest
for the landed DA/DB/DC/T/S/G/R/J dependency set, including S's real grants.
There is no private filename prefix. Each database is dropped after the test.
