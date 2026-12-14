# Evaluation

`./scripts/eval` runs the independent defense set through three arms. It measures
runtime outcomes, correctness checks, structured-response validity, retrieval,
refusal, latency and ledger cost. Failed trials stay in their denominators.
Semantic correctness remains pending until an independent judge supplies it.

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
receipts and reconciled call accounting. A limit selects independent cases and
also includes any required clean controls. Omit it for the full set. Provider
credit blocked the previous hosted qualification; a scripted run does not remove
that blocker.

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
