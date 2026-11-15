# Lane G verification

All records, model responses and prices are explicitly synthetic. No model
endpoint is contacted. DA/DB/DC migrations are real provider files, applied in
an explicit frozen manifest prefix while C/P's runner is unavailable. Each test
uses a fresh disposable database. Only G's tests are run.

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python pytest 'psycopg[binary]' jsonschema
docker compose -p eng-g -f db/tests/G/compose.yaml up -d --wait
.venv/bin/python -m pytest -q tests/engine/G db/tests/G \
  --basetemp <home>/.cache/agents/pytest/eng-g --tb=short
docker compose -p eng-g -f db/tests/G/compose.yaml down -v
```

The concurrency test uses eight actual database connections. Other checks cover
campaign, rolling and daily caps, configured role/call limits, integer rounding,
partial/missing usage, retries, crash liability, exact completion replay,
read-committed isolation, source/run attribution, append-only history, restricted
state audit, unknown pricing, response reuse, family independence, qualification
admission, shared capacity, health probing and both wire adapters.

Final acceptance uses R's real `Storage` and migration 0018e. Its tiny synthetic
files live under an explicit test mount marker in pytest scratch; no live captures
or external-drive availability are implied. No provider stand-in remains. The
C/P migration runner is still represented by the explicit ordered prefix.

## Integrated checks

Run `./scripts/check G` with `RAIL_TEST_DATABASE_URL` pointing to a disposable
PostgreSQL 18 server. The fixture uses P's checksummed runner and C's manifest
for the landed DA/DB/DC/T/S/G/R/J dependency set, including S's real grants.
There is no private filename prefix. Each database is dropped after the test.
