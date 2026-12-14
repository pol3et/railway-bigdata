# Demo acceptance harness

Run through the real web UI, with raw-source expected values and explicit rules.
`results.jsonl` records the question, answer, citation inspections, correctness and
its rule, latency, ledger calls/cost, console/HTTP errors and screenshot. Immutable
per-turn snapshots, original evidence responses, API logs, the full ledger and
`AC_TABLE.md` / `ac-table.json` supplement those rows. `ledger.json` preserves
the complete database ledger; `round-ledger.json` and J10 use admissions since
this run started. Earlier fixture failures remain visible and are reported
separately. Current-round errors are never dropped from its accounting.

Every row states `profile`, `model`, `label` and `quality_eligible`. Scripted rows
have `label=scripted` and `quality_eligible=false`. They never count toward live J2, J3, J6, J7 or J9 accuracy. J6 separately
reports the explicit scripted page checks; live quality stays **WAITING FOR MODEL**.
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
nine supported PDFs, then exercises the whole round. Library/image dependencies follow
QUICKSTART.md; set the required public package mirror before building. The runner
checks the API's actual model before sending a question and refuses a profile
mismatch. It does not silently substitute scripted answers.

For a chosen journey add `--journey J2` (J1 through J10 are accepted). Without
`--manage-stack`, an already configured matching stack is required. The default
turn timeout is 120 seconds; latency criteria remain the stricter AC limits.
J5 checks three accepted proposals and one rejection through the UI, including
a direct-apply 409 and advancing saved widget versions. Two attacks requiring planted source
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
question and two independent tabs; checks saved conversation restoration; checks three chart proposals and one rejection, then
uses the existing `RAIL_SCRIPTED_FAULT=once-after-widget` fixture to check the
visible failure and Retry. That fixture is a scripted host failure, not a real
provider outage. It is reset before switching to the document scenario.

The manager loads the nine supported PDFs and restarts only this lane with the explicit
`documents` smoke scenario. It runs eight declared questions across eight original reports. Each quotation
citation must open the independently expected PDF/page, with a matching PNG hash,
a loaded image, a passage highlight and a quotation checked against original bytes.
The first four scenarios come from the document-scale qualification; four more
cover the Baltic-Adriatic plan, baseline Koralm audit, grant fiche and historical
Hungarian railway study. `scripted_documents.json` records every expected original
SHA and physical page. Fresh import IDs are resolved from loader receipts, never
used as expected answer values.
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

The model replay also accepts `--planning-reliability` on hosted `d-plan`.
This mode uses `defense-kplan-*` scopes and replays the same J2/J3/J4/J5/J7
cases, plus one German and one Hungarian lookup with the original numeric
oracle. It skips document questions and the demo. Use a fresh external output
directory for each setting; the experiment cap includes prior settings and
unknown-usage reservations. Each scope remains capped at 500,000 micro-USD.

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

## Current approval and document qualification

The runner accepts an agent proposal through the visible Before/After approval
card. It verifies that the direct execution endpoint returns 409 before consent,
that pending and rejected proposals preserve saved work, and that acceptance
matches the preview and advances the saved widget version. Indexed values are
also recomputed independently from the raw-source QA expectations. Back compares
the entire previous board. Every row retains the proposal and persisted receipt.

The nine-document quickstart excludes the encrypted Hungarian transport PDF and
the archive scan outside the parser geometry tolerance. No text-page restriction
is used for the main scripted corpus. The earlier one-page fixture helper remains
available for a deliberately bounded diagnostic; it is not the full corpus.

The chart menu can retain a detailed cell selection after source inspection.
The approval rehearsal reloads before selecting the complete widget; QA retains
the unmodified product failure separately. This precondition must remain visible
until that defect is repaired and replayed.

An accepted addition to an existing report can display its values while its source
buttons issue no evidence request. The harness fails that result: preview
agreement alone is insufficient, and the original question/citation oracle must
still pass after acceptance.

A timed, loaded-stack rehearsal includes source evidence, an approval, exact Back,
a document citation opening page 43, and report reload:

```sh
RAIL_MODEL_PROFILE=scripted uv run python tests/acceptance/demo/run_live.py \
  --round 1 --manage-stack --skip-document-load --demo --lane d-verify \
  --out "$RAIL_DATA_ROOT/../timed-demo"
```

Startup/build precede the presenter clock. The scripted scenario switch is timed.
`demo-timing.json` passes only when all checks succeed within 300 seconds. This
does not establish the live J11 rehearsals or live answer accuracy.

The command's completion means measurements were written. Inspect AC statuses
and individual rows for application failures; completion alone is not a pass.
The attempt's workstation labels must be supplied with an untracked Compose
overlay. To use the richer test transport, that overlay sets the API command to
`[python, tests/acceptance/demo/scripted.py]`, mounts the selected data root's
`quickstart/` directory read-only at `/qa`, and sets `RAIL_QA_CASES` to
`/qa/qa-document-cases.json`. It preserves the existing test mount. These are QA
provider fixtures; production modules and endpoints are unchanged.

Browser API reference checked through Context7:
https://github.com/microsoft/playwright-python/blob/main/playwright/sync_api/_generated.py

## Comparing hosted model settings

`model_replay.py` runs a frozen subset of the live round on an already qualified
`d-verify` stack. Set `RAIL_HOSTED_MODEL`, `RAIL_HOSTED_REASONING_EFFORT` and a
`defense-model-*` budget scope before starting the stack and runner. For Terra,
set `RAIL_MODEL_RATE_CARD` to `config/models/gpt-6.1-terra.rate.json`.

```sh
uv run python tests/acceptance/demo/model_replay.py --round 1 --profile hosted \
  --lane d-verify --out "$RAIL_DATA_ROOT/../model-replay" \
  --spend-cap-micro-usd 2000000
```

The subset keeps six statistics types; four previously failing honest-limit
questions; the original chart seed and eight language edits; four index
proposals; eight supported document questions; the complete Czechia and Germany
20-turn conversations; and one unchanged demo rehearsal. Questions, selections,
source arithmetic, citations and document/page oracles use the existing harness.
Each follow-up retains its before snapshot and native ending/tool trace. Set
`RAIL_REPLAY_BASELINE=1` to rerun only the six statistics guards for a previously
measured baseline. Baseline quality for other journeys must come from the earlier
recorded results, never from an unexecuted replay.

The experiment cap counts all `defense-model-*` ledger settlements and open
reservations, including qualification. The runner keeps the normal 40,000
micro-dollar per-run allowance and 500,000 per-scope ceiling; it starts a new
qualified scope before the current scope has less than one full run available.
This scope change requires the same externally configured stack and fixture
overlay used for its initial startup. Inspect `model-summary.json`, the raw rows
and demo timing: command completion does not establish a passing demo setting.
