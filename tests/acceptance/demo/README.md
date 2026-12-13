# Demo acceptance harness

Run through the real web UI, with raw-source expected values and explicit rules.
`results.jsonl` records the question, answer, citation inspections, correctness and
its rule, latency, ledger calls/cost, console/HTTP errors and screenshot. Immutable
per-turn snapshots, original evidence responses, API logs, the full ledger and
`AC_TABLE.md` / `ac-table.json` supplement those rows.

Every row states `profile`, `model`, `label` and `quality_eligible`. Scripted rows
have `label=scripted` and `quality_eligible=false`. They never count toward J2,
J3, J6, J7 or J9; those AC rows say **WAITING FOR MODEL** on a scripted run.
J1, chart control/undo mechanics and robustness are reported as **scripted-path**
measurements. A scripted PDF quotation/page check is plumbing evidence only.

## Prepare independent expectations

Use the verified release bundle in a fresh lane-owned data root. The generator
verifies raw capture hashes and computes expectations with CSV arithmetic. Each
value records its original capture-relative path and physical CSV line number;
PDF expectations record original files, pages and text checked directly against
the originals. The app's answers never supply expected numbers. Golden files are
not loaded, imported or compared. The five draft attack proposals are copied from
the brief's designated historical file, not the golden set.

```sh
uv run python tests/acceptance/demo/expected.py --root "$RAIL_DATA_ROOT"
uv run pytest -q tests/acceptance/demo/test_rules.py tests/acceptance/demo/test_support.py \
  --basetemp "$HOME/.cache/agents/pytest/demo-harness"
```

The corpus contains 46 single questions (22 statistics, 11 limits, 8 supported document
questions, 5 attacks; one limit also exercises a missing PDF), 10 chart actions and three conversations of 20 turns.
The additional fixed quickstart comparison is only for scripted qualification.

## One command for a live round

First choose a hosted or course profile and the private credential-file path as
in QUICKSTART.md; connect the course VPN if required. Do not open a credential
file in the harness. Set the assigned budget scope and approved caps explicitly.
The currently supported scope ceiling is 500000 micro-USD; use the assigned
40000 run cap. Do not use another scope to repeat an unresolved provider attempt.
Only run a paid round after the owner has restored credit/authorized its budget.

The data root must contain the verified unpacked bundle and README marker. Set
`RAIL_QUICKSTART=1`, `RAIL_WEB_PORT=3231`, `RAIL_POSTGRES_PORT=55631` and an isolated
external `RAIL_OUTPUT_ROOT` as in the lane instructions. Keep the fixture label
exports required by the active attempt. Choose a new output directory every run.

```sh
RAIL_MODEL_PROFILE=hosted uv run python tests/acceptance/demo/run_live.py \
  --round 1 --manage-stack --lane d-verify --url http://localhost:3231 \
  --out "$RAIL_DATA_ROOT/../qa-round-1"
```

Use `RAIL_MODEL_PROFILE=course` in that same command for the course profile.
`--manage-stack` verifies/builds images, starts the selected profile, loads the
11 PDFs, then exercises the whole round. Library/image dependencies follow
QUICKSTART.md; set the required public package mirror before building. The runner
checks the API's actual model before sending a question and refuses a profile
mismatch. It does not silently substitute scripted answers.

For a chosen journey add `--journey J2` (J1 through J10 are accepted). Without
`--manage-stack`, an already configured matching stack is required. The default
turn timeout is 120 seconds; latency criteria remain the stricter AC limits.
J5 is explicitly not in this candidate. Two attacks requiring planted source
fixtures are skipped rather than counted safe. A true provider-outage/Retry test
is reported untested until a safe operator-arranged failure or per-request cap
control is supplied. No new product hook is added for that test.

## Qualify the harness with zero hosted calls

```sh
RAIL_MODEL_PROFILE=scripted uv run python tests/acceptance/demo/run_live.py \
  --round 1 --manage-stack --lane d-verify --url http://localhost:3231 \
  --out "$RAIL_DATA_ROOT/../scripted-harness-round-1"
```

This uses the explicit fixed quickstart statistics scenario; clicks chart
controls; verifies all values/units/citations stay unchanged; compares the whole
restored board after Back; reloads during streaming; tests Stop, a subsequent
question and two independent tabs; checks saved conversation restoration; then
uses the existing `RAIL_SCRIPTED_FAULT=once-after-widget` fixture to check the
visible failure and Retry. That fixture is a scripted host failure, not a real
provider outage. It is reset before switching to the document scenario.

The manager loads the PDFs and restarts only this lane with the explicit
`documents` smoke scenario. It clicks the quotation citation, opens the stored
page image and verifies the quotation against the original pinned PDF bytes.
If documents were already loaded, `--skip-document-load` reuses their receipts.
The smoke model does not interpret arbitrary QA questions; fixed replays cannot
establish question-answering or conversation quality.

For an externally managed document-only check, set the stack's
`RAIL_SCRIPTED_SCENARIO=documents`, restart it, and use `--scenario documents
--journey J6`. Without a manager the harness does not alter another stack.

The runner deliberately leaves the stack running for inspection. Finish with
`./scripts/quickstart stop --lane d-verify` and `./scripts/lane-clean d-verify`.
Keep result media and raw data under the lane's external data root. Reports in
`.ship` contain text and pointers only.

## History and honest limits

Attempt a1's invalid cap was an orchestrator error, not a product defect.
The orchestrator subsequently established the cause of a2's hosted qualification
failure: account credit exhausted (`/responses` 429 `credit_balance_exhausted`,
while `/models` returned 200). It is not a product defect. Attempt a3 makes zero
hosted calls. Scripted qualification establishes harness behavior only; the live
quality round still waits for credit or the course model.

The five-minute human rehearsal is [DEMO_SCRIPT.md](DEMO_SCRIPT.md). The harness
captures its statistics/chart/document/persistence building blocks; this does not
establish three live, second-device J11 rehearsals.

Browser API reference consulted through Context7:
https://github.com/microsoft/playwright-python/blob/main/tests/async/page/test_page_wait_for_response.py

## Known bundle blockers and the bounded document fixture

The complete release bundle is currently blocked in product code. In the a3
measurement, QUICKSTART's loader published three PDFs, then the annual report
publication lost its database backend (signal 9; the database's OOM flag was set).
The normal document question with those three reports then reached its snapshot
registration deadline. Those failures remain separate from harness qualification.
The runner records them; do not call an interrupted import a complete bundle pass.

To qualify citation/page capture independently, a fresh scripted stack can publish
one original text page through the existing operator intake page-range contract:

```sh
uv run python tests/acceptance/demo/seed_document_fixture.py \
  --lane d-verify --capture-id koralm-audit-2025 --page 43
RAIL_SCRIPTED_SCENARIO=documents ./scripts/dev --lane d-verify
RAIL_MODEL_PROFILE=scripted uv run python tests/acceptance/demo/run_live.py \
  --round 1 --scenario documents --journey J6 \
  --out "$RAIL_DATA_ROOT/../bounded-document-qualification"
```

This requires a fresh lane-owned data root and database, the verified unpacked
bundle and a built/started scripted stack. It changes only a fixture manifest's
text page selection; the original PDF bytes, URL, hash, physical page number and
all original page images are retained. Page 43 contains the smoke search term.
It publishes 39 text passages from that selected page, not the complete report's
text. `fixture-manifest.json` records the selection. The helper refuses a paid
profile or changed original bytes. It does not fix or qualify full-bundle intake.

A whole scripted harness run after seeding can use `--manage-stack
--skip-document-load`. Its JSONL rows remain scripted, the AC table records the
bounded fixture scope and J6 quality remains WAITING FOR MODEL. The normal live
command continues to use the complete eleven-PDF loader.

The command's completion means measurements were written. Inspect AC statuses
and individual rows for application failures; completion alone is not a pass.
PDF decoding reference checked through Context7:
https://pypdfium2.readthedocs.io/en/stable/python_api.html
