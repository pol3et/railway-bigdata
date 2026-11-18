# Wave-zero contracts

These files freeze lane C of the 17 November plan. JSON Schema draft 2020-12
files are the canonical source. Edit those files, update the relevant examples,
then regenerate bindings. Do not edit generated Python or TypeScript.

Run from the repository root, using Python 3.12:

```sh
uv sync --python 3.12.15 --frozen
npm install --prefix tests/engine/C/.tools --no-save --package-lock=false --ignore-scripts typescript@5.9.3
.venv/bin/python contracts/generate.py --check
./scripts/check-contracts -q
# Live table/key integration checks additionally require the disposable server:
docker compose --env-file /dev/null -p eng-int -f infra/containers/compose.test.yaml up -d --wait
RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres ./scripts/check C -q
# At the end of the integration session:
docker compose --env-file /dev/null -p eng-int -f infra/containers/compose.test.yaml down -v
```

`./scripts/check C` runs both the standalone contract tests and the live
`db/tests/C` storage audit through C's manifest and P's runner. The TypeScript
test also recognizes `web/node_modules/typescript/bin/tsc` or `tsc` on PATH.
`./scripts/check-contracts` remains the standalone offline contract suite.
No test fetches source data or calls a model. The storage audit creates and drops
its own database; it does not apply migrations to an existing application database.

The contract checker validates all schemas and local references, the valid and
invalid examples, fixture hashes, table counts, migration order, ownership and
regeneration. Pytest additionally exercises mutation rejection, the generated
types, a TypeScript consumer with expected compile errors, and the synthetic PDF.

`migrations.json` is append-only: its array defines application order, regardless
of numeric filenames. Append new entries at the tail; never insert, rename or
reorder published entries. `migration-prefix.json` records the published prefix
for offline validation. When publishing additional migrations, extend that
baseline only at its tail, preserving every existing entry. Do not reset the
baseline to make a conflicting manifest pass. The runner independently refuses
changed SQL checksums or reordered positions in each database's applied history.

| Files | Consumers |
| --- | --- |
| `migrations.json`, `table-keys.json`, `schema/writers.schema.json` | DA/DB/DC/T/S/G/H/R database lanes |
| `ownership.json` | Every lane and integration |
| `schema/request-context.schema.json`, `tools/*.model.schema.json`, `tools/*.host.schema.json`, `tools/profiles.json` | RR, TE, TW, RL |
| `schema/value.schema.json`, `column`, `execution`, `widget`, `view`, `cell-view`, `selection` | V, W, VW, U |
| `schema/acquisition.schema.json`, `artifact`, `jobs`, `handoff`, `doc-model`, `document-read`, `internal-ports` | R, J, A, B, D, E, Q, N, F |
| `jobs/processor.schema.json`, `jobs/cut-registry.json`, `jobs/*.payload.schema.json`, `jobs/*.result.schema.json` | Component owners and J |
| `schema/model.schema.json` | G and all remote-model callers |
| `schema/answer.schema.json`, `stream`, `stream-client`, `stream-protocol.json`, `endpoints.json` | RL, ST, U, EV |
| `schema/feedback.schema.json`, `review-bundle`, `label-return`, `prelabel`, `golden-case`, `page-gold`, `signals.json` | H, LA, LP, EH, ED, EV |
| `examples/manifest.json`, `tests/fixtures/contracts/examples/manifest.json` | All lanes' development/conformance tests |

Schema IDs use the reserved `railway.invalid` host as identifiers. Register all
local schemas with `referencing.Registry`; never fetch these URLs. `check.py`
contains the reference loader. A schema's `$defs` are addressable through its
ID plus `#/$defs/<name>`; table names retain their dot, for example
`writers.schema.json#/$defs/serve.result_input`.

Generated bindings live in `src/railway_engine/contracts/` and
`web/src/generated/`. Python uses `TypedDict`/`Literal`/unions; TypeScript uses
closed structural types. JSON Schema is still required at trust boundaries:
static types cannot enforce lengths, regexes, cross-field constraints, scope,
foreign keys or source evidence. The generated port protocols describe
serializable request envelopes and byte-stream boundaries without implementing
the owning services. `ViewModule` has a generic component return type; a React
consumer uses `ViewModule<React.ReactNode>`.

`digest.json` pins canonical JSON and the shared fixture bytes using SHA256.
Generated files embed that digest. Regeneration is deterministic and offline;
`--check` is read-only. The source-specification hashes and interpretations are
in `sources.json` and [decisions.md](decisions.md).

The shared examples are development inputs, never held-out gold or course
evidence. Their JSON states whether facts are specification quotations or
synthetic. No live capture, parser, database integration, model qualification
or course result is claimed by this freeze.

Statistics presentation adds optional, versioned host-owned fields. A coverage
entry's `gap` (`statistics-gap/1`) groups only matching metric, geography, binding,
frequency and typed missing reason; `ranges` never bridge missing periods, and
`cells` retain every inspected missing cell. An answer's `limitation`
(`statistics-limitation/2`) preserves the terminal code and distinguishes deadlines,
budgets, cancellations, failed checks/plans, unavailable data, model qualification,
service failure and unsupported requests. Version 1 remains readable. Legacy answers omit both fields and
remain valid. These fields are excluded from model answer tools.

A clear place with an unavailable measure uses `report_not_held`, not an
ambiguity refusal. The model reviews the accepted measure definitions and
returns the requested measure and verbatim request spans. The host checks the
place identity, complete reviewed catalogue and any answerable Ask. The optional
host-owned `unheld_measure` field records `statistics-gap-admission/2`; unlike
version 1 it needs no invented binding or period. Held alternative spans come
from checked observations, and saved choices require an explicit click.
Web discovery uses the existing M41 offer and consent path. Before spending,
the database rechecks the parent answer, request spans and accepted metric
versions. A changed catalogue invalidates the offer. Explanations require
documentary evidence; the missing-measure response asserts no causes.

Skill manifests may declare `scope_fallback` for a legacy binder's unresolved
scope. It can use only the router's recorded second choice, before output or a
prior switch, retaining the original deadline and budgets. The subsequent
planner determines whether the request is ambiguous, held or not held.
Mixed numeric answers execute only in the statistics skill. Refusal must use
the recorded switch before terminal planning, or retain coverage and choices.

Stream protocol 7 allows one to four checked question options, with free text
always available. Optional `explanations` contain host rule rejection sentences.
The host states the choice from compiled alternatives; unchecked planner questions
and labels remain trace data. A single usable alternative is not discarded or
expanded into invented choices.

ST's local `statistics-display/1` formats validated decimal strings and unit
labels without changing scale. Each value segment keeps its exact source cell
and `unit_code`; raw claims are still checked before display formatting. Saved
displays without a version remain readable.

The additive `x-version` revisions Ask 2.1, SkillManifest 2.1 and
AgenticObservation 1.1 retain their persisted envelope tags. Ask adds optional
`requested` output requirements, patch replacement of those requirements,
time statistics and reviewed unit scaling. The statistics skill requires the
checklist for new text plans and retains it during repair; legacy saved Asks
remain valid. Observation check records add an optional failure reason. The
schema digest and generated tool schemas pin these revisions; changed skill
bundles receive new versions in `config/skills/versions.json`.

New persisted statistics results carry `presentation_version: 2`. Calculation
metadata retains the checked step parameters and operand measure descriptions;
claims, summaries and widget annotations use these to name growth rates, windows,
shares, ratios and differences. `statistics-summary/2` uses neutral grammatical
templates and display rounding (at most one decimal, two for ratios, and no added
native precision for means/differences). Raw cells and lineage stay exact. Summary
version 1 is validated with its original templates for replay. Numerical widget
annotations cite the input evidence of their own series.
Reviewed unit scaling shifts displayed decimal places to retain equivalent native
precision: 96162 thousand tonnes can display as 96.162 million tonnes.

Ask revision 2.2 gives model-facing requested fields explicit operation and unit
code descriptions without invalidating saved declarations. Invalid code fields
may be repaired; all valid original requirements survive. Coverage checks use
bound unit codes, selected sets and selection-preserving dependencies. Repair
feedback names missing requests and available operations separately from visible
host-owned explanations. SummaryDraft revision 1.1 adds the rank form and
StatisticsSummary revision 2.1 admits its checked population reference; new rank
results retain the checked population before top-N filtering in `rank_context`.
Older stored results keep their existing presentation templates.
