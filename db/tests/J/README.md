# J acceptance

All fixtures are synthetic. DA's real migrations are mandatory; there is no foundation stand-in. The ordered prefix plus J migration is applied once under a small **test-only** version table because P/C's migrator is not merged. Tests require a disposable database; reset disables append-only triggers only while clearing fixture rows, restores them before exercising runtime operations, and leaves all checks/foreign keys enabled. The suite uses a bootstrap connection because S's runtime grants are not merged. Do not target a production database.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python pytest 'psycopg[binary]' pgqueuer jsonschema
mkdir -p <home>/.cache/agents/pytest
docker compose -p eng-j -f db/tests/J/compose.yaml up -d --wait
RAIL_JOB_BACKEND=thin-ledger .venv/bin/python -m pytest tests/engine/J -q --basetemp=<home>/.cache/agents/pytest/eng-j
RAIL_JOB_BACKEND=pgqueuer .venv/bin/python -m pytest tests/engine/J -q --basetemp=<home>/.cache/agents/pytest/eng-j
docker compose -p eng-j -f db/tests/J/compose.yaml exec -T db psql -X -U postgres -d railway_j -f - < db/tests/J/reference.sql
docker compose -p eng-j -f db/tests/J/compose.yaml down -v
```

Only port 55415 is bound, on loopback. The Postgres/vector image digest matches DA's verified image. `RAIL_J_TEST_DSN` can override the disposable DSN. Do not run the two suites concurrently: they reset the same fixture tables. Three tests target only PgQueuer-specific delivery details; all eleven named lane tests execute under both choices.

The tests cover eight real concurrent database connections, retry deadlines, real session termination during publication, process termination, scoped events plus LISTEN/NOTIFY, cancellation/dequeue and cancellation/publication lock races, flow/retry/continuation attribution, fallback recovery, provider slot reservation and CLI/conformance execution. `Harness.room` / `Harness.no_room` are explicitly **test-only G stand-ins**. The real G budget port must pass the budget gate before full runner acceptance / enabling Fetch. No provider API request is made by this suite.
