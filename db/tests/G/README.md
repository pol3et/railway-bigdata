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

Before R integration, `FrozenStorage` in `test_gateway.py` is a temporary port
stand-in which writes synthetic artifact register rows. It must be replaced by
R's actual store for final acceptance when R completes. No fixture fakes model
billing as course evidence.
