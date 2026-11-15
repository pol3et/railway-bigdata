# Wave-zero contracts

These files freeze lane C of the 17 November plan. JSON Schema draft 2020-12
files are the canonical source. Edit those files, update the relevant examples,
then regenerate bindings. Do not edit generated Python or TypeScript.

Run from the repository root, using Python 3.12:

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python pytest==9.2.0 jsonschema==4.26.0 pypdf==7.1.0
npm install --prefix tests/engine/C/.tools --no-save --package-lock=false typescript@7.0.2
.venv/bin/python contracts/generate.py
.venv/bin/python contracts/generate.py --check
.venv/bin/python contracts/check.py
.venv/bin/python -m pytest tests/engine/C/ -q
```

Lane P can dispatch `scripts/check-contracts` to `contracts/check.py` and
`scripts/check C` to the pytest command. The TypeScript test also recognizes
`web/node_modules/typescript/bin/tsc` or `tsc` on PATH. These checks are local,
make no network requests, start no services and require no secrets. No SQL
suite belongs to C: it reserves migrations but does not implement them.

The contract checker validates all schemas and local references, the valid and
invalid examples, fixture hashes, table counts, migration order, ownership and
regeneration. Pytest additionally exercises mutation rejection, the generated
types, a TypeScript consumer with expected compile errors, and the synthetic PDF.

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
