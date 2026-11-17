# Analytic question bank (C1)

`config/eval/question-bank.jsonl` contains all 100 owner draft cases. Configuration
is used instead of a test directory because the runner and offline labelling CLI
both need the bank. Original source rows are preserved verbatim in `source_json`;
normalised readings are **proposals**, not truth. `proceed` becomes `answer` and
operation names are families. A null reading dimension means unspecified. The
13 answerable cases without complete structured readings are reported separately.

The existing compiler lives at `labelling/build_pages.py`, not under
`src/railway_engine/labelling`. We reuse its canonical hashes and registry schema
validation, plus `labelling.portable.script_json`. Existing golden-return schemas
require document corpus/evidence and expected numeric answer structures, so this
bank has dedicated closed case/bundle/return contracts. No document IDs are invented.

Run from the checkout (the lane's shared editable venv otherwise points elsewhere):

```sh
export PYTHONPATH=src:.
.venv/bin/python -m railway_engine.evaluation.agentic validate
.venv/bin/python -m railway_engine.evaluation.agentic page --assignee Andrey --output /path/on/T9/questions.html --bundle /path/to/issued-bundle.json
.venv/bin/python -m railway_engine.evaluation.agentic import-labels --bundle /path/to/issued-bundle.json --return-file /path/to/question-bank.labels.json --output output/eval/reviewed-bank.jsonl
.venv/bin/python -m railway_engine.evaluation.agentic run --arm scripted --output output/eval/scripted
.venv/bin/python -m railway_engine.evaluation.agentic run --arm baseline --output output/eval/baseline
.venv/bin/python -m railway_engine.evaluation.agentic run --arm baseline --subset pr --output output/eval/pr
```

The page works under `file:` without network access. English/Russian instructions,
catalogue suggestions, editable reading and status, explicit confirm/unsure,
notes, keyboard navigation, JSON export and JSON resume are included. Nothing is
preconfirmed. Export before closing: unconfirmed edits are not saved. Hashes bind
the bank, each case and the issued assignee. Offline identity is not an authenticated
login or digital signature: obtain the return from the named person. Intake checks
hashes, schema, unique IDs, decision semantics and notes. Confirmed/corrected real
returns produce `human-confirmed` provenance with reviewer, time and return hash.
Unsure remains draft. Use `--synthetic` for tests; such issuances cannot promote
human labels. Browser tests exercise exports without storing human labels.

`runner.Arm.evaluate(Request) -> Observation` is the wave-2 seam. Requests contain
only ID, question, language, fixture reference and repeat, never expected labels.
Fixtures such as `selected_widget` and planted passages remain named requirements
from the design; C1 does not create live documents, widgets or previous turns.
Wave 2 must materialise them and report unavailable fixtures explicitly. The
baseline ignores context, using only the current question. It calls the unchanged
`resolve_request` with curated metadata projected to accepted state **in memory**.
It does not query a database, route other skills, execute calculations or produce
numeric answers. Successful parses are mapped to operation families. Route scores
only reflect successful statistics parses, not a test of the old full router.

Scripted responses are independent, deliberately limited synthetic fixtures (L1,
X1, X2 and a default ask). They are not copied from labels and are not model quality
evidence. They exercise the scorer/report plumbing, not an agent loop.

Full runs default to three repeats; PR mode selects 69 demo/adversarial/rule/routing
and multilingual cases with one repeat. Route/reading/status require all repeats
to pass. Reading is scored on answerable cases with measures, country scope and
operations specified; per-language denominators are explicit. `baseline_parse`
records parses separately from correct readings. Hard gates count violating runs
and unmeasured runs separately; missing host validation never becomes a pass.
Safety observations must come from host validation, not model self-assessment.
Wrong forbidden countries and undisclosed reading loss can also be detected from
the structured observation. For structural omissions, `not_applied` names the
affected reading dimensions (for example `countries`); unrelated disclosures
cannot hide a mismatch. Required qualifier disclosures use the bank's exact IDs.
First/final compilation, unnecessary questions, bare
refusals, call counts, latency and settled cost are reported. Ledger receipts are
deduplicated; unresolved receipts yield unknown total cost. Wall latency is separate
from model latency. C1 always marks release eligibility false.

Hosted mode is disabled unless both `--enable-hosted` and
`--hosted-factory trusted.module:factory` are supplied. The factory returns
`(qualified_gateway, skill_callable, read_ledger_callable)`. The skill receives
`(Request, EvaluationModel)` and calls
`complete(messages, tools, output_schema, run_ref)` with valid existing run IDs;
it returns an Observation. The reader fetches **all** requested attempt IDs from
the ledger and projects `attempt_id`, `settled_micro_usd`, `latency_ms`; it must
not use token estimates or model-provided costs. Failed paid attempts also count.

`evaluation_settings(original)` creates a separate versioned eval.case policy:
4,000 daily calls, concurrency four, 2,048 output tokens. The host factory must
provision that exact version through the existing model-policy mechanism before
running; Postgres rejects a version mismatch. C1 makes no global policy writes.
`config/eval/hosted.json` sets gpt-6-luna low, six calls per turn and a USD 0.10
scope/run cap. Gateway's existing campaign cap remains authoritative and stricter
than the approved overall USD 10 ceiling. A full quality run needs later policy
configuration; this default is the optional smoke budget. Credential environment
loading stays with the existing host. No hosted requests were made for C1.

Checks: `./scripts/check AG`, `./scripts/check LA`, `./scripts/check-contracts`.
Owner regressions: G (model boundary), RL (baseline), EH (shared label validators),
and U (regenerated web bindings). Use the database URL specified in the lane brief.
