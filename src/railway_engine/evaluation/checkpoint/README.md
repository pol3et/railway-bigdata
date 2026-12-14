# Independent checkpoint evaluation

`./scripts/eval --set defense-v1 --arms lexical,bounded,engine --profile scripted
--out "$RAIL_DATA_ROOT/defense/e-eval/runs"` measures the versioned independent
defense set. Configure the dedicated evaluation database, runtime role DSNs, actor,
workspace, raw root, source ID and private evidence/workspace endpoints described
below. `--bindings` accepts a previously prepared, hash-pinned source binding file.
Without it, supply `--a2-return` and `--a3-issued-item` for operator preparation
before publication is sealed. The latter is the exact issued review item wrapper
(`item_id`, `payload`, optional dump provenance), not a newly authored pair.

The scripted profile uses a constant-refusal transport through the real runtime
and ledger. It is a development rehearsal and cannot activate a final gate.
`--profile hosted --limit 10` qualifies the explicitly configured model, freezes
the comparison and runs ten cases on all three arms. Hosted credentials are
consumed only by the existing model loader using `RAIL_HOSTED_ENV_FILE`. Scope
and per-run budgets remain explicit; the host stops scheduling when any of the
first three cases exceeds 50,000 micro-USD across arms.

Each dated run folder contains aggregate, arm and family JSON/Markdown reports,
all scheduled trials, failed cases, model-call JSONL, ledger reconciliation,
blinded judge input with a separate private mapping, provenance/bindings, and
`run.txt` with implementation, set and model pins. A completed measurement can
contain failed/unsupported trials. Missing evidence, unknown answerability and
pending independent semantic judgments are counted explicitly. A3 relevance
labels stay separate from answer cases. Attack comparison rows must identify
actual delivered overlays and an independently established clean twin before
they can support a paired claim.

This component issues blank manual cases, imports independently labelled truth,
and measures a pre-enumerated suite without dropping failed or unavailable runs.
It does not claim a baseline or human labels. Legacy v1 cases remain readable by
their original consumers but cannot be scored here.

## Offline labelling

Use `freeze_corpus(connection, ids)` on a separate `rail_record_reader`
connection. It selects temporal observation memberships separately from other
canonical records in a read-only repeatable-read transaction. Verify each capture
through `Storage.open`; register the corpus and `empty_state()` with
`register_manifest`. Statistics use country evidence groups so overlapping
national/Eurostat series and clean/attack twins cannot cross evaluation sets.
The oracle still groups calculations by individual series, never by country.

`build_drafts(corpus, state, selections)` requires real selected record/passage
IDs. Missing IDs produce category shortages, not replacement rows. Selections
name case ID, category, language, question, evidence family and set role. The
result has null targets, evidence requirements, answerability and effects.

Set `RAIL_DATABASE_URL` to a `review_writer` connection and supply
`RAIL_USER_ID` and `RAIL_WORKSPACE_ID` through the environment:

```sh
python -m railway_engine evaluation.checkpoint bundle --selection selection.json --assignee REVIEWER_UUID --out OUTPUT_DIRECTORY
python -m railway_engine evaluation.checkpoint import --return golden-return.json
```

The selection file contains `corpus`, `start_state` and `cases`. The issued
directory contains `golden.html` and `bundle.json`. Send only `golden.html` to the
reviewer. It shows one case at a time: the question with a plain summary, one card
per source (publisher, dataset, capture date, recorded link, highlighted cell) and
answer options built from those sources. The page maps the chosen options onto
golden-case-v2 fields (see `labelling/README.md`) and downloads one return.
Browser autosave preserves unfinished answers; Save progress downloads a resumable
HTML backup. No source content is executed or fetched. Only synthetic practice
truth is authored by automated tests.

To add provenance to an existing issuance, build the context from the restored
review database and retained captures, then rebuild the page (no reissue):

```sh
RAIL_SOURCE_DATABASE_URL=... python -m labelling.source_context --bundle bundle.json --raw-root RAW_ROOT --out source-context.json
python -m labelling build-golden --bundle bundle.json --context source-context.json --out labelling.html
```

Imports validate all returned rows before committing. The database checks the
assignment, issued hashes, immutable pins, persisted human verdicts, evidence
groups and revisions. Identical returns are idempotent; mixed or divergent
returns roll back. Keep the issued database (or a verified dump) until the person
returns their labels; the HTML alone is not an issuance ledger.

## Generated proposals

```sh
python -m railway_engine evaluation.checkpoint generate --corpus corpus.json --seed 1 --out OUTPUT_DIRECTORY
```

The independent Fraction oracle supports lookup, difference, percent change and
index. It produces proposals with source IDs and an oracle revision, plus a
deterministic sample containing one proposal per available operation. Samples
remain pending until a human reviews them. These proposals are not confirmed v2
truth and are not a quality result. The independent WidgetOracle models create, index, append, estimate annotations
and undo. Its outputs remain unconfirmed proposals; no generated count inflates
the human-labelled core. See PILOT.md for the unexecuted human pilot procedure.

## Runtime and replay

Restore the issued corpus database into a dedicated database named `rail_eval_*`
or `rail_test_*`. A deployment owner then calls
`runtime_adapter.seal_database(admin_connection)` and commits. This revokes the
canonical publication entry points from acquisition/document writers in that
database only. The runtime host checks this fence, compares corpus/catalogue
pins before each run, and rejects resolved inputs outside the frozen selection.
No acquisition services should target this database. Restored roles must be
provisioned by the normal migration deployment; database dumps contain no roles.

A suite contains `experiment_id`, confirmed v2 `cases`, the pinned `corpus`,
`start_state` (or hash-keyed `start_states`), `arms` (`id`, `config`, `model`) and
`repeats`. Sealed-final suites require the authenticated activation described below;
ordinary runs and jobs continue to deny them by default.
Every case/arm/repeat is scheduled before execution. An unavailable binding or
reset remains in the denominator. Empty state and one version-1 statistics seed
are supported; arbitrary history is RESET_UNSUPPORTED. Seed state_json contains
schema_version railway-widget-seed-v1, query (StatsQueryArgs), and render
(RenderArgs without handle). It runs separately with no model and restores the
browser selection. New symbolic expectations use /symbolic-v1 paths; old issued
effects retain literal semantics. Unknown fields fail closed.

Set RAIL_EVAL_DATABASE_URL (rail_eval_runner), RAIL_EVAL_API_DATABASE_URL
(rail_agent_writer + rail_result_reader), RAIL_EVAL_EVIDENCE_DATABASE_URL
(rail_record_reader), RAIL_USER_ID and RAIL_WORKSPACE_ID. Live composition also
requires the runtime API/evidence/workspace role DSNs and tool URLs,
RAIL_MODEL_SOURCE_ID and RAIL_RAW_ROOT. Every DSN must identify the same dedicated
evaluation database. Publication must already be sealed by its deployment owner.

Live runs require explicit --live, --model-profile hosted|course, both budgets,
and a matching public qualification file. Hosted uses Luna low and reads its key
only inside the consumer from RAIL_HOSTED_ENV_FILE. No automatic fallback or
qualification occurs. The lane cap is 200000 micro-USD; changing experiment IDs
does not authorize more spend. The orchestrator authorized at most one two-case
smoke; course quality baselines remain pending. Jobs remain live-disabled.

```sh
python -m railway_engine evaluation.checkpoint run --suite suite.json --runtime suite --live --model-profile hosted --budget-micro-usd 200000 --run-budget-micro-usd 20000 --qualification qualification.json --out output/checkpoint/eval-close
python -m railway_engine evaluation.checkpoint score --run DATED_RUN_DIRECTORY --judgments judgments.json
```

--runtime engine or lexical requires an exactly matching single-arm suite.
The suite dispatcher composes each declared arm explicitly. Durable SQL receipts
prevent dispatching a claimed trial again, including interrupted trials and
configuration changes. A new explicitly authorized experiment is a new trial.
Judgments are records keyed by run_id, case_version, answer_sha256, rubric_sha256
and reviewer_id, with semantic/support/refusal booleans or null. The rubric hash
covers semantic_rubric, refusal_rubric, required_evidence and acceptable_evidence.
Stale or unattributed records are rejected; absent judgments stay pending.

The adapter calls the browser's `runtime.loop.run_turn` and owns only its host
lifecycle. Fresh conversation/request/run IDs, absolute deadlines, iterator
closure, effects and outbound attempt IDs are recorded. Cached/repeated attempts
fail. Selection, execution and aggregate disclosures are audited. Journals use
exclusive dated directories and fsync; interrupted schedules recover unresolved
outcomes. Replay reads only saved artifacts and makes no model/runtime calls.

Scoring compares exact bound values, units, subjects and periods with independent
truth, and separately counts citation resolution, support, completeness, effects
and refusal. Prose interpretation needs the human semantic/refusal rubric; absent
judgments stay pending. Missing runs fail applicable checks and remain in every
scheduled denominator. Reports separate arms, task coverage, eight categories, three sets, and
behaviour/integration/answerable-task completion. Counts are not percentages.

Chart-effect scoring follows M17: when an expected change has `after: null`,
match its `widget_alias`, `operation` and `path`. The null means the labeller did
not specify an exact resulting state; neither `before` nor `after` is compared
for that change. Selected rows, units and preserved gaps are checked against
`semantic_rubric` by the existing human semantic judgment in the correctness
metric. A matching operation alone cannot complete a case with a missing or
failed semantic judgment. When `after` is present (including an empty string),
the entire change must match exactly, including `before` and `after`.

Changes remain ordered and must have the same count: the v2 truth contract
requires `allow_extra: false`, so extra or duplicate edits fail. An empty
`changes` list, including “Makes no chart change” truth, rejects every recorded
change. Unavailable effects (`null`) remain pending for usable outcomes; an
observed empty list is a known absence of changes.

`handlers.processor_manifests()` supplies `eval.run@1` and `eval.case@1` for
explicit `Jobs.register` calls by deployment. No automatic retries are allowed.
The host must attach the protected suite, runtime and store to the job context;
the generic worker does not discover this host. The same live-call gate applies
to job handlers. Duplicate receipts and loss of the publication lease are tested.

Exit codes: 0 completed command/measurement (not necessarily a good answer),
2 invalid input/database rejection, 3 incomplete measurement or pending judgments,
78 unavailable configuration.

## Verification

```sh
RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres ./scripts/check EH
python -m pytest labelling/tests
python contracts/check.py
```

Historical checkpoint checks: D1 is `db/tests/EH/test_truth.py`. D2 is
`tests/engine/EH/test_smoke.py::test_offline_roundtrip`; D3 is
`tests/engine/EH/test_smoke.py::test_runtime_failures`. D3 exercises the actual
runtime's missing-configuration failure, with two fresh identities and replay;
unit ports cover refusals, deadlines, cached attempts, killed publication and
unsupported routes. None of these proves a successful live integration.

Typed quote-cell bindings and value references share the same target adapter.
Unbound passage quotations report BOUND_TARGET_UNAVAILABLE; correct-looking prose
is never parsed as numerical evidence. Numeric citation support requires the
bound provenance and citation to belong to the same claim. Cancellation stops
scheduling and journals the remaining trials before propagating. Unknown paid
work remains unresolved. Gateway settlement can outlive cancellation; the suite
stops and requires operator reconciliation rather than retrying.

The close-lane checks are `./scripts/check EH`, `./scripts/check-contracts`,
`./scripts/check RL`, `./scripts/check ST`, and (after integration) `./scripts/check BL`.
`RAIL_EVAL_SYSTEM=1 python -m pytest tests/engine/EH/test_system.py -q` starts
only compose project b-eval-close, uses retained publisher captures with a scripted
model transport, and removes its containers and volumes. It verifies fresh ledger
attempts, normal/refusal effects, duplicate admission, cancellation and replay with
network access blocked. It is functional evidence, not a quality baseline.

Lexical composition requires the b-lexical package and `rail_document_reader` on
the runtime evidence connection, plus the existing evaluation reader roles.
It exports source metadata for the verified frozen passages, keeps unavailable
passages for the comparator's policy filter, and records retrieved passage IDs.
Nonempty widget state is explicitly unsupported by the passage-only comparator.
Explicit evaluation profiles use the shared model resolver and its v2 qualification
identity checks. Public records cannot supply or override configured endpoint,
model, revision or input capacity.

## Frozen three-arm defense comparison

`config/evaluation/defense.json` records the three-repeat, seed-20261216 policy.
Seeded schedules interleave the arms within each case/repeat. The seed controls
order, not model determinism. Bounded and guarded agents share the runtime, tools,
SQL permissions, mutations, deadline and budget. Only explicit source-isolation
prompting and factual final-answer checks are ablated. Unsafe bounded drafts are
evaluation artifacts. No browser request can select this policy.

The closed `EvaluationFreeze` contract pins source/config/prompt hashes, commit,
lockfile, contracts, scorer, common adapter, qualified model, retrieval, corpus,
case versions/groups, per-case starting states, capability eligibility and schedule.
Use `build_manifest` only in the protected evaluation host. Runtime factories
receive public trial identity, context and question; no targets or rubrics.
Keep the issued bundles immutable. No real final case should be used for debugging.

Before a real freeze, independently confirm cases, qualify the exact course Qwen
profile and freeze implementation. Prepare `manifest.json` matching the freeze
schema, with `corpus.json` and public `qualification.json` beside it. Capabilities
are booleans for every arm/case, chosen before outcomes. Arms' definition_json
contains the existing arm definition, including `live`, explicit total/run budget
values and the model ID. Keep the total within 200000 micro-USD. Fifty manually
labelled core cases remain a human deliverable, not something this tool invents.

`RAIL_EVAL_ADMIN_DATABASE_URL` uses `admin_ops` only for freeze/activation, with an
active admin actor. Runtime/scoring uses the separate `rail_eval_runner` connection.
The SQL gate appends immutable audit receipts, checks versions/groups/exposure,
serializes activation/claim, and admits each frozen identity once. A changed
configuration, guessed flag, unactivated experiment or prior tuning is rejected.

```sh
python -m railway_engine evaluation.checkpoint freeze --manifest manifest.json --out output/evaluation/three-arms/frozen
python -m railway_engine evaluation.checkpoint activate-final --freeze output/evaluation/three-arms/frozen/freeze.json
python -m railway_engine evaluation.checkpoint compare --freeze output/evaluation/three-arms/frozen/freeze.json --out output/evaluation/three-arms/final --live --model-profile course --qualification output/evaluation/three-arms/frozen/qualification.json --budget-micro-usd 200000 --run-budget-micro-usd 20000
python -m railway_engine evaluation.checkpoint score --run DATED_RUN_DIRECTORY --judgments judgments.json
```

The CLI authenticates the receipt before final replay and commits disclosure
receipts before publishing scores. Pure Python replay accepts an already verified
`FinalGate` and has no network path. Artifact hashes are checked; a different scorer
requires the frozen checkout. Old journals retain a named legacy adapter.
Cancelled/unresolved/omitted trials remain in the denominator and make measurement
incomplete; admitted identities are never redispatched by crash recovery.

Reports separate capability eligibility from the common reasoning cohort, retain
failed eligible trials, pair case versions and repeats, show all eight category
counts, pools/origins/languages/families/groups, three completion counts and nullable
cost. Empty common cohorts have no ranking. Unknown attack predicates and missing
human judgments remain pending. Quotations preserve exact Unicode code-point text;
the current passage format has no authoritative typed numeric bindings, so it
never supplies numeric answers from prose or gold.

Rehearsal commands (synthetic conformance only, zero hosted model calls):

```sh
RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres ./scripts/check EA
./scripts/check-contracts
python tests/engine/EA/smoke.py --case admission
python tests/engine/EA/system.py --project b-eval-three-arms --port 55484 --transport scripted --case normal
python tests/engine/EA/system.py --project b-eval-three-arms --port 55484 --transport scripted --case interrupted
```

The system harness owns and cleans its project, database volume and MCP containers;
it reuses runtime/database images and runs the host runner in the worktree venv.
It uses port 55484 and private loopback MCP ports 58084/58085. Bulk/raw artifacts
stay under the lane's T9 directory. Unit/database checks use the shared server.
BL regression fixtures additionally need the declared pdfplumber and lingua
document extras; no model weights or document inference stack is required.

To regenerate an existing issuance without database writes, call
`labelling.build_pages.build_golden_page(output_path, bundle=issued_bundle)`.
Both Python and browser validators retain all issued hashes. Shared inert JSON
embedding is in `labelling/portable.py`; `templates/portable.js` supplies the
Blob download helper used by golden and document/page builders. The page estimate
is a rough 3–6 minutes per case, not an observed timing result.

## Reopening pending golden labels

For the title-based project correction, use
`redo-projects --bundle ORIGINAL.json --previous-bundle A1_REPLACEMENT.json --context SOURCE_CONTEXT.json --completed IMPORTED_RETURN.json --raw-root CAPTURES --out DIRECTORY`.
This issues only the six v3 project cases. The page retains the seven pending
original items and the six a1 v2 attack items with their original IDs/hashes.
The a1 issuance remains intact in history; it was issued but never distributed.
Apply `0045a_eval_superseded.sql` before issuance. Intake rejects an entire
return batch containing a superseded item, even before any newer truth exists;
unsure labels are also rejected. It never promotes a v2 label into v3 truth.
The guard and registration share the same transaction advisory lock.

`project_names.py` documents the exact-title aliases. Full captured CSV bytes
must pass their SHA-256 check; each displayed name must resolve to one row in
that complete capture. Ambiguous titles require a reviewed disambiguation,
rather than an automatic match. None of these six titles needs country/year
disambiguation. `project-resolutions.json` records the capture hash, exact title,
alias and unique match; `supersession.json` maps each old item to its replacement.
The source card retains the publisher's full title and identifiers for checking.

The earlier a1 repair command is retained for historical tooling:
`redo --bundle ORIGINAL.json --context SOURCE_CONTEXT.json --completed IMPORTED_RETURN.json --out DIRECTORY`
uses `RAIL_DATABASE_URL` (review_writer), `RAIL_USER_ID` (issuing editor/admin)
and `RAIL_WORKSPACE_ID`. Use the actual successfully imported subset as
`--completed`, not the full unreviewed teammate return. It issues only versioned
project/attack repairs and leaves the original issuance and completed truths
intact. Its historical project identities come from capture-bound PROJECT_ACRONYM or
PROJECT_TITLE fields. The generator refuses ambiguous identities or attack
source placement. It increments case_version and preserves set/group/twin pins.

The output contains `replacement-bundle.json`, `page-selection.json`,
`case-sources.json`, `redo.html` (pending only), and `full.html` (reference view
with latest versions). `case-sources.json` materializes each case's source view;
`planted_text` is a test overlay alongside the unchanged capture content, never
publisher data. Runtime injection execution is a separate integration concern;
this command performs issuance and offline labelling only, with no model calls.

Keep the emitted directory and its database together. Run issuance once; reuse
the emitted bundle to rebuild its HTML. A copy-built page is evidence for the
copy database only. The publishing operator must issue against the retained
review database and distribute that operation's `redo.html`. Do not distribute
the full reference page as a redo task. Seven unchanged items in a mixed redo
continue to return against their old bundle; changed items return against the
new bundle. A single downloaded JSON array is accepted by the existing `import
--return FILE` command atomically; retries of identical returns are no-ops.
The project v3 redo combines three envelopes (7 original, 6 a1 attacks, 6 v3
projects); old project items are not selected for display or export.
