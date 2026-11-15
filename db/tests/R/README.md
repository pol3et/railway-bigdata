# R acceptance

Use only project `eng-r`, publishing Postgres on `127.0.0.1:55422`. Tests create and drop unique databases, applying real DA/DB/DC/R/J migrations in explicit plan order. This dependency-closed prefix is a test-local substitute for C/P's migration manifest runner; it is not a production migration list. Network responses are synthetic transport fixtures; no provider implementation is substituted. Parsed document rows are synthetic readiness fixtures, not evidence that E ran.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python pytest 'psycopg[binary]' warcio jsonschema pgqueuer ruff
docker compose -p eng-r -f db/tests/R/compose.yaml up -d --wait
RAIL_JOB_BACKEND=thin-ledger .venv/bin/python -m pytest -q tests/engine/R db/tests/R --tb=short --basetemp=<home>/.cache/agents/pytest/eng-r
RAIL_JOB_BACKEND=pgqueuer .venv/bin/python -m pytest -q tests/engine/R db/tests/R --tb=short --basetemp=<home>/.cache/agents/pytest/eng-r
PYTHONPATH=src .venv/bin/python db/tests/R/acceptance.py
docker compose -p eng-r -f db/tests/R/compose.yaml down -v
```

The CLI acceptance script uses a tiny synthetic blob on the real external drive, checks that dry-run preserves it, then removes only its own disposable root/database. It also attempts the plan's central command and reports its real exit/output. P's missing dispatcher is not fabricated. No destructive cleanup against user data is performed; applied and forced cleanup cases run only on disposable synthetic fixtures.

The R migration adds no business table. Production runtime-role grants remain S's responsibility. All production source paths in this lane are under storage, acquisition/gateway, acquisition/requests and migration 0018e. No legacy runtime file is changed.

## Integrated checks

Run `./scripts/check R` with `RAIL_TEST_DATABASE_URL` pointing to a disposable
PostgreSQL 18 server. The fixture uses P's checksummed runner and C's manifest
for the landed DA/DB/DC/T/S/G/R/J dependency set, including S's real grants.
There is no private filename prefix. Each database is dropped after the test.
