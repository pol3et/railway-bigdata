# Foundation acceptance

These checks cover the draft planning foundation. They do not activate statistics
or claim scoped runtime persistence, chip handling, or live publisher data.

Use the assigned evidence directory for `RAIL_FOUND_EVIDENCE`, an existing verified
runtime image tag for `RAIL_FOUND_BASE_IMAGE`, and compose project `b-ag2-found`.
The image reuses runtime dependencies. Generate read-only mounts for the shared
environment's pure-Python pytest packages; no dependency copy or download is needed:

```sh
PYTHONPATH=$PWD/src .venv/bin/python -m tests.engine.AP.foundation --case docker-deps --out "$RAIL_FOUND_EVIDENCE"
```

The compose prefix is:

```sh
docker compose --env-file /dev/null -p b-ag2-found -f tests/engine/AP/compose.foundation.yaml -f "$RAIL_FOUND_EVIDENCE/compose.test-deps.json"
```

Append `build runner`, then run each of `schemas`, `faults`, and `system` with
`run --rm runner python -m tests.engine.AP.foundation --case CASE --out /evidence/CASE`.
Finish with `down --volumes --remove-orphans`. The system case creates and drops
its own database on the shared test server; it never changes that server's lifecycle.
It checks both wire adapters, scripted qualification and two independently checked
synthetic numeric examples, with snapshot-mutation rejection and citations.

The separate host-only `qualify-live` case requires explicit owner authorization,
the designated environment-file variable, and the T9 marker. It dispatches at most
one low-effort hosted call, caps reservation/spend at 50,000 micro-USD, and records
the ledger settlement. The dispatch marker prohibits retrying a started attempt.
One passing `forced_plan` measurement alone is not a complete planning admission.
