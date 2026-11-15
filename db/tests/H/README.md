# H verification

All fixtures are synthetic. Tests use real C/P manifest migrations, DA/DB/DC
schema, T publication, S role grants, and J's publication transaction. T and S's
own test harnesses are untouched. The public helper creates/drops random test
databases; no production database or live data is used.

```sh
uv venv --python 3.12 .venv
uv sync --frozen --group dev
RAIL_TEST_POSTGRES_PORT=55440 docker compose --env-file /dev/null -p eng-h -f infra/containers/compose.test.yaml up -d --wait
RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55440/postgres ./scripts/check H -q --basetemp=<home>/.cache/agents/pytest/eng-h
uvx ruff check src/railway_engine/review db/tests/H --output-format concise
.venv/bin/python -m compileall -q src/railway_engine/review db/tests/H
RAIL_TEST_POSTGRES_PORT=55440 docker compose --env-file /dev/null -p eng-h -f infra/containers/compose.test.yaml down --volumes --remove-orphans
```

The component CLI is exercised in a subprocess against a disposable database.
The job tests cover duplicate delivery and lost leases for each of the four
handlers. Real concurrent database connections test import serialization;
disconnect and forced writer failure test rollback. Only R's unmerged
`Storage.open` boundary uses a small in-memory test double.

Research started with the plan, final rulings, provider reports and local DDL /
contracts. Ref returned “Not enough credits”; the fallback consulted the official
[PostgreSQL CREATE FUNCTION security guidance](https://www.postgresql.org/docs/18/sql-createfunction.html#SQL-CREATEFUNCTION-SECURITY).
Privileged functions use a fixed trusted search path, qualified objects and
explicit grants; PUBLIC execution stays denied by DA's default privileges.
