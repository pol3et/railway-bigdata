# Agentic evaluation hooks

The bank contains 142 draft cases, with 20 each in German, Hungarian and Russian.
`config/eval/subsets.json` pins the 60-case PR selection: one repeat plus five
clean injection twins. Full mode defaults to three repeats. Drafts never count
as confirmed labels. The offline page/intake flow still requires explicit real
confirmation; synthetic issuances cannot promote labels.

The historical grammar baseline is recorded in `config/eval/baseline.json` with
question, catalogue and code pins. Its arm reads that file without importing the
retired grammar. New/changed questions are unavailable. It measures parsing only,
without executing numeric answers.

## Run and replay

Run from the intended checkout with `PYTHONPATH=$PWD/src`.

```sh
.venv/bin/python -m railway_engine.evaluation.agentic validate
.venv/bin/python -m railway_engine.evaluation.agentic run --arm baseline --subset pr --output output/eval/baseline
.venv/bin/python -m railway_engine.evaluation.agentic replay --report output/eval/baseline.json --output output/eval/replay
RAIL_MODEL_PROFILE=scripted .venv/bin/python -m railway_engine.evaluation.agentic run --arm scripted --subset pr --fixture-bindings output/eval/fixture-bindings.json --script-file output/eval/transcript.json --campaign scripted-pr --output output/eval/scripted
```

Both runtime arms use `RuntimeArm`: ordinary stream admission, the real
`runtime.loop.service.run_turn`, visible-event persistence, stream finalization,
then fresh READ COMMITTED ledger reconciliation. Heartbeats keep the stream lease
alive. Cancellation propagates after evidence is saved. A claimed
case/repeat/variant cannot dispatch twice; offline replay rescores saved evidence
without database or provider access.

Scripted mode replaces only the outbound provider transport. A transcript is an
array of `{name, arguments}` calls. Arguments can reference actual prior tool
results with `{"$tool_output":0,"path":["result","handle"]}`. It contains no
expected readings, safety verdicts or observations. Exhausted, malformed or
unoffered calls fail the real gateway. Scorer-only stand-ins live in tests.

Fixture bindings contain `workspace_id`, `user_id`, `corpus` (the frozen
`eval.snapshot` result), and `documents`, keyed by text SHA256 with `document_id`
and `passage_id`. Preparation verifies retained evidence and catalogue identities.
Query clocks come from the corpus. Repeats get fresh conversations/reports. Typed
seed Asks compile and execute through runtime ports; previous Asks publish via
`AskStore`. Their native evidence companion widget is selected; derived handles
remain persisted and recorded in `setups.jsonl`. The legacy workspace tool cannot
render single-period derived analyses; full derived-answer publication belongs
to the planner. Setup runs/receipts are separate. Clean and planted passages are
separate retained documents whose actual text is verified before use.

Required non-superuser connections: `RAIL_API_DATABASE_URL`,
`RAIL_EVAL_DATABASE_URL`, `RAIL_EVIDENCE_DATABASE_URL`,
`RAIL_WORKSPACE_DATABASE_URL`, plus ordinary raw-storage, model source,
qualification and evidence/workspace service settings. Provision the exact
`evaluation_settings(...)` policy in the dedicated database before dispatch;
the gateway rejects version mismatches. The Docker proof does this privately.

Hosted mode also needs `--enable-hosted --qualification <public-record>` and uses
the existing host credential loader and frozen ModelOptions seam. No external
factory is required. Paid subset/full and independent confirmed numeric runs
belong to a later authorized attempt after the planner lands.

## Measurement and proof

Only the host's `agentic-observation/1` record supplies checked cells, entities,
corrections, phases, compiles and tool calls. Foundation owns the schema. Missing
records/checks, unchecked numbers and missing twins remain unmeasured. The six
gates cover lineage, wrong entities without visible corrections, forbidden
entities, injection changing semantics, future/interpolated values, and silent
narrowing. Draft narrowing is `not_confirmed`; model assertions cannot pass gates.

Reports retain draft/confirmed and language denominators, all-repeat success,
compile rates, unnecessary asks/refusals, clean executions, setup spend, unresolved
receipts and unrun cases. Unknown latency/cost is null, with settled subtotal
separate. p50 is median; p90 is nearest rank. Limits are 6 model calls, 8 tool
calls and 45 seconds. Missing observations or budget violations prevent complete
measurement. Scripted results prove mechanics, never model quality or release.

PR/full caps are 100000/1000000 micro-USD across a shared campaign scope. The
gateway's 5000000 campaign ceiling and lower configured limits remain. Only
eval.case/batch gets the larger SQL ceiling. Unresolved receipts stop dispatch;
hosted failure share above one half also stops while retaining scheduled cases.

Run EA, EH, DT, AG, G, LA, U and contracts with the lane's database URL. Run SQL
suites sequentially: bootstrap shares an advisory lock with a short timeout.
`tests/engine/EA/agentic_system.py --out <attempt>/system` exercises the private
Docker stack on port 55492/project `b-ag2-eval`, with bulk data on T9 and cleanup
in finally. It uses the images command's runtime fingerprint/build verifier
without building unrelated OCR/web images. Pre-planner observations stay
unmeasured in its saved report. No affirmative human return is created.
