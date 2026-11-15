# DC migration checks

These are PostgreSQL SQL integration tests driven by pytest/psycopg. They own a
temporary database on the lane's disposable Docker service; each test rolls back
its synthetic rows, and the session drops its database even when a test fails.
No real dataset, model call, credential file or live endpoint is used.

From the `eng-dc` worktree:

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python pytest 'psycopg[binary]'
docker compose -p eng-dc -f db/tests/DC/compose.yaml up -d --wait
.venv/bin/python -m pytest -q db/tests/DC
docker compose -p eng-dc -f db/tests/DC/compose.yaml down -v
```

The test service publishes only `127.0.0.1:55414`. It uses trust authentication
inside this disposable local service. The image is pinned to the tested digest.
Package manifests and the shared `scripts/check` helper belong to P.

DA and DB are merged and always required; all provider stand-ins have been removed. The test
fixture applies an explicitly ordered prefix, never a filesystem glob. Production
migration version tracking and the canonical manifest belong to P/C.

## Contract choices

- All 14 DC tables carry non-null workspace scope. References to scoped parents
  carry that scope in the foreign key; global user/evidence records remain global.
- Handles encode 128 random bits as 32 lowercase hex digits after `h_`, are globally
  unique, and require a conversation. Read authorization belongs to S/tool hosts.
- Version parents preserve both the previous version number and stable ID. Reports
  pin `(workspace_id, widget_id, widget_version)` and reject half-specified pins.
- `0016` defers the *creation* of cross-group keys until their parents exist. Keys
  check immediately; the message/run cycle alone permits explicit deferred checking
  within a transaction. References use deletion restriction, never cascade.
- `core.reject_change()` protects all conversation/serving rows and truncation.
  Logged administrative transitions, final turn recording, revocation, closed JSON
  schema validation and application grants remain S's responsibility. No custom
  bypass setting, writer function or streaming adapter is introduced by DC.
- Signal `details` is an object bounded to 16 KiB of serialized JSON. Polymorphic
  feedback targets, shown-widget arrays and other nested payload references are
  validated by their designated writer; SQL enforces relational scope and shape.

Reviewed against the frozen plan, M 3.11–3.12/7.3, and the official PostgreSQL
[constraint documentation](https://www.postgresql.org/docs/18/ddl-constraints.html).
Ref's documentation provider reported exhausted credits during research; official
PostgreSQL documentation was used as fallback.

Integration: the harness now selects DA/DB/DC from `contracts/migrations.json`
through `infra.containers.test_support.migrated_test_database`; no private prefix
or version table remains. `RAIL_TEST_DATABASE_URL` overrides the disposable
server (default remains loopback 55414). Use `./scripts/check DC` after starting
the chosen test server.
