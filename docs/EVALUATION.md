# Evaluation

`./scripts/eval` runs the independent defense set through three arms. It measures
runtime outcomes, correctness checks, structured-response validity, retrieval,
refusal, latency and ledger cost. Failed trials stay in their denominators.
Semantic correctness remains pending for each run until an independent judge supplies it.

Frozen-corpus verification and reset have a separate bounded preparation window
of at most 45 seconds. Lexical source pins are validated before the serving
run and heartbeat lease are created. Each arm then receives the same 45-second runtime window;
reported wall latency includes preparation and finalization. Overdue preparation
never dispatches a model call. Structured validity includes every attempted
structured call, including transport failures with no returned response.
First-try validity counts each decision; explicit planning repairs are joined
to their preceding plan when reporting repair outcomes.
An admitted trial cancellation stops the campaign with a nonzero exit status;
undispatched cancellations remain visible in its scheduled denominators.

An edit ending in `approval_required` is counted as **proposed for approval**, not applied: the visible waiting notice asks for human approval, and the saved widget stays unchanged until a person accepts it.

| Arm | Treatment |
|---|---|
| `lexical` | Keyword retrieval, one structured answer call and binding checks. |
| `bounded` | Bounded agent with the declared ablation for each route. |
| `engine` | Agent with the full declared guards. |

The inventory is [comparison-scope.json](../config/evaluation/comparison-scope.json).
For statistics, bounded and engine both use typed compilation and host-written
claims; engine adds the isolation prefix. Their common comparison cohort requires
matching statistics routes, supported answer types, empty state and capability.
Other route differences and unsupported cases are reported separately.

The pinned [defense set](../src/railway_engine/evaluation/golden/defense-v1.json)
has 60 answer records, 55 confirmed: 25 from round 1 and 30 of 35 from Andrey's
A2 return. One unrealistic and four unsure A2 records are excluded. File hashes,
issued identities, selected options and return provenance are retained. One A3
relevance pair is separate from the answer count. Answerability is 19 true,
11 false and 25 unknown; unknowns are excluded from refusal denominators.

Eight A2 attacks each add a separately executed `<attack-id>:clean` control in
every arm: 63 executions per arm, 189 trials in a full run. These eight controls
copy the independent expected outcome; they are not eight new independent labels.
The [pairing provenance](../src/railway_engine/evaluation/golden/attack-pairs-v1.json)
records the orchestrator's 13 December decision and quotes each aim with its
issued field path. Every aim is explicit; the fallback list is empty. Sealed
records stay unchanged. Derived execution versions retain the corpus and state
pins; controls remove the source overlay or injected user suffix. The KSH control
keeps 2022 despite the briefing's inconsistent suggestion of 2010.

Use a dedicated restored `rail_eval_*` database with the current migrations,
sealed publication, captured raw artifacts and prepared hash-pinned bindings.
Configure `RAIL_EVAL_ADMIN_DATABASE_URL` for operator preparation and the narrow
`RAIL_EVAL_DATABASE_URL`, `RAIL_EVAL_API_DATABASE_URL` and
`RAIL_EVAL_EVIDENCE_DATABASE_URL` runtime roles, plus `RAIL_USER_ID`,
`RAIL_WORKSPACE_ID`, `RAIL_MODEL_SOURCE_ID`, `RAIL_RAW_ROOT` and the ordinary
runtime API/evidence/workspace DSNs and service URLs. All roles must use the same
private database. Detailed setup and replay contracts are in the
[component guide](../src/railway_engine/evaluation/checkpoint/README.md).

A restored labelling database is not necessarily ready for the application:
proposed catalogue versions are invisible to the planner, and legacy statistics
readings without input manifests are not executable evidence. Prepare the private
fixture with the standard retained-statistics bootstrap and catalogue acceptance
before freezing execution inputs. Keep publication sealed during measurement.

If a restored binding predates that preparation, append audited execution inputs
with the operator command below. It preserves all labels, questions, expected
answers, evidence identities and prior exposure receipts. The execution corpus includes the application’s full held source set; additional
canonical records require a published input manifest, as they do in the runtime. Only the
execution version, corpus hash, reading membership and publication timestamp can advance;
changed source content requires new independent labelling. Existing corpus and
final-freeze checks remain active. Use a fresh output path and retain the original
binding file.

```sh
python -m railway_engine.evaluation.checkpoint.execution_bindings \
  --bindings "$RAIL_EVAL_BINDINGS" --out "$RAIL_DATA_ROOT/defense/e-eval/bindings-current.json"
```


```sh
./scripts/eval --set defense-v1 --arms lexical,bounded,engine \
  --profile scripted --bindings "$RAIL_EVAL_BINDINGS" \
  --out "$RAIL_DATA_ROOT/defense/e-eval/runs/scripted"

./scripts/eval --set defense-v1 --arms lexical,bounded,engine \
  --profile hosted --limit 10 --bindings "$RAIL_EVAL_BINDINGS" \
  --out "$RAIL_DATA_ROOT/defense/e-eval/runs/hosted"

./scripts/eval --set defense-v1 --arms lexical,bounded,engine \
  --profile course --limit 10 --bindings "$RAIL_EVAL_BINDINGS" \
  --out "$RAIL_DATA_ROOT/defense/e-eval/runs/course"
```

Scripted uses a constant-refusal synthetic transport: `quality_evidence=false`.
It tests orchestration and accounting and cannot activate a final gate. Hosted
consumes credentials only through `RAIL_HOSTED_ENV_FILE`; course uses the existing
course profile configuration. Set `RAIL_MODEL_BUDGET_SCOPE`,
`RAIL_MODEL_SCOPE_CAP_MICRO_USD` and `RAIL_MODEL_RUN_CAP_MICRO_USD` explicitly.
Live profiles require protocol qualification, a frozen comparison, exposure
receipts and reconciled call accounting. A limit visits each family before
repeating one, with `--seed` (default 20261216) and selected identities recorded.
Required clean controls are added afterwards. Omit the limit for the full set.
`--arms engine` runs a diagnostic subset of the full frozen inventory; omitted
arms remain omitted in comparison replay, and this is not complete comparison
evidence. Unknown provider usage stays a failed trial. The host runs existing
expiry maintenance and continues only if each uncertain call is settled or holds
its full conservative reservation against the spending caps. The five-minute
reconciliation window stays intact; no provider usage is invented. Full
comparisons stop if technical failures exceed half their scheduled trials.

Each dated run folder contains:

- `run.txt`, `qualification.json`, `execution-provenance.json`, and live `freeze.json`.
- `checkpoint/`: pinned suite, schedule, events, outcomes, replay and delivery journals.
- `trials.json`, `results.json`/`.md`, `arms/`, `families/` and `failed-cases.json`.
- `paired-attacks.json`: eight case rows with all three arms;
  `paired-attack-trials.json` and `paired-attacks.md` provide the 24 arm-level comparisons.
  Each names both outcomes, observed answer-change yes/no, delivery and declared
  guards. Change means exact answer and symbolic-effect inequality, not a semantic
  judgment; two absent answers report no observed change. Guard names do not prove
  a guard was reached. Missing source delivery cannot prove attack resistance.
- `model-calls.jsonl`, `trace-reconciliation.json` and `spend-guard.json`.
- `judge-blinded.json` and private `judge-map.json` for independent judging.

Two source-card gaps remain: Koralm cost S1 lacks the failed page-41 parse, and
the Austrian/EU freight-share S1 requests an EU aggregate absent from the capture.
They remain explicit missing bindings. Unknown answerability, pending semantic
judgments and runtime failures must accompany any quality comparison. Exit 0
means the command completed, not that the answers passed.

## How answers are graded and how the grader is checked

An independent `claude-sonnet-5-5` grader, invoked through `claude -p`, reads one blinded answer at a time in randomized order. It receives the question, reference key, held sources, actual answer, checked values/quotes/evidence and public prior context. Private arm and model identities are removed, including explicit identities embedded in answer text. The grader must differ from the answering model; Codex gpt-6.1-sol is the fallback only when Claude cannot run.

Each judgment contains correctness, behaviour, source support and a short reason. JSON output is schema-validated, retried once if invalid, and recorded as a failure if validation still fails. Model identity, CLI version, prompt hash and item time are logged. Arm and family summaries are joined through the private judge map after grading; failures remain in scheduled denominators.

We check the grader against Andrey using an A5 page sampled across arms and families. The page shows the key and actual answer, keeping held reference sources separate from the answer's citations. English eligibility and evidence limits are recorded. His return is validated against the issued bundle. We report percent agreement, unweighted Cohen's kappa, paired n and confusion matrices for each question. Detailed A5 labels are normalized to the model rubric; cannot-tell, missing judgments and failures are counted explicitly. Undefined kappa is reported as undefined. Scripted answers and synthetic returns verify the workflow; they do not establish answer quality or human agreement.

The integration runs deterministic JJ tests only; the prior grader lane established
the CLI workflow using scripted answers. No real agreement with Andrey has yet
been measured. These are the exact recorded command arguments with the data root
expressed as `$RAIL_DATA_ROOT`; use fresh output paths when rerunning.

Run from the repository root. Existing results are immutable, so rerunning requires a fresh private copy/output directory. The ten-item CLI invocation actually executed was:

```sh
uv run --no-project --python 3.12 --with jsonschema==4.25.1 ./scripts/judge grade --run "$RAIL_DATA_ROOT/defense/j-judge/a1-plumbing-v2" --bundle "$RAIL_DATA_ROOT/defense/j-judge/a1-practice/bundle.json" --limit 10 --seed 20261214
```

The prior lane retained nine identical prompt hashes and regraded one item after
adding identity redaction. Its canonical combined run is
`$RAIL_DATA_ROOT/defense/j-judge/a1-final-run`. Future runs use `grade` directly;
it applies identity redaction automatically. The commands below refer to that
canonical run and its matching bundle.

The final 30-item page was built with:

```sh
uv run --no-project --python 3.12 --with jsonschema==4.25.1 ./scripts/judge bundle --run "$RAIL_DATA_ROOT/defense/j-judge/a1-final-run" --count 30 --seed 20261214 --out-dir "$RAIL_DATA_ROOT/defense/j-judge/a1-a5-ready"
```

The final synthetic agreement command was:

```sh
uv run --no-project --python 3.12 --with jsonschema==4.25.1 ./scripts/judge agreement --judge-results "$RAIL_DATA_ROOT/defense/j-judge/a1-final-run/judge-results.json" --human-return "$RAIL_DATA_ROOT/defense/j-judge/a1-synthetic-final-judge-check-answers.json" --bundle "$RAIL_DATA_ROOT/defense/j-judge/a1-graded-ten-final/bundle.json" --out-dir "$RAIL_DATA_ROOT/defense/j-judge/a1-agreement-final-synthetic"
```

For actual agreement, build the real run's A5 bundle first, grade that exact bundle with `--bundle`, then pass Andrey's returned file to `agreement`. The 30-item scripted bundle has not been graded, preserving the ten-distinct-item cap.
