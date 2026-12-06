# Platform integration contract

P owns the launcher, dependency manifests, container recipes and these platform
operations. There are no application service stand-ins in production. CLI calls
to missing components return 78; a missing health command cannot report healthy.

## Component commands

Each component owner adds `cli.py` in its owned package and exports
`main(argv: list[str]) -> int`. The fixed loader runs it with:

```sh
python -m railway_engine component jobs worker --lane net --queue acquisition
python -m railway_engine component tools.evidence serve --host 0.0.0.0 --port 8001
```

The statistics command is `python -m railway_engine acquisition.stats collect
--slice checkpoint-statistics` (or the equivalent `component acquisition.stats`
form). This is the executable spelling of the plan's proposed `acq collect`;
`acq` is not a component package. Project acquisition will expose its own component
command. The loader does not infer a source from an alias.

D's PDFium and Pillow renderer dependencies, and R's warcio, are pinned in the
default locked environment so the scoped checks need no ad-hoc installs.

No shared registration or CLI edit is needed. `api.stream`, `tools.evidence`,
`tools.workspace` and `jobs` are the Compose component names. Server
components implement `serve` and `health`; jobs implements `worker`, `reaper`
and `health`. Health must check the running service and dependencies, not merely
that a new command process can import a module. API serves `/health`. U supplies
the web app; Z owns final composition. Queue names and concurrency settings are
platform starting values, to reconcile with J's registry on integration.
Set `RAIL_JOB_BACKEND` explicitly to J's gate-tested selection; there is no
platform default asserting that an untested custom backend is ready.

Document workers receive `RAIL_DATABASE_URL` for the `doc_writer` login,
separately from `RAIL_JOB_DATABASE_URL` for `job_runner`. The latter has no raw
write capability. D's handler uses the former for R storage registration/read.

The interactive model worker uses `interactive`; matcher, judge, triage and
prelabel use separate `batch-*` queues and one worker slot each. These queues
do not override G's shared provider cap. Role-specific model settings remain
in G's `config/roles.yaml`, not in this platform inventory. Every HTTP service
is private; the lane publishes only Postgres on loopback port 55411.

## Migrations and extension probe

The runner consumes C's `contracts/migrations.json`, in list order:

```json
{"migrations":[{"file":"0001_extensions.sql","owner":"DA"}]}
```

`file` is either a basename below `db/migrations/` or a root-relative path
starting with `db/migrations/`. Files not listed are never run. Missing files,
duplicate paths and path escapes stop before opening the database. C owns this
manifest; the example documents the consumed shape and is not a replacement.
Each step and its checksum commit in one transaction under a session advisory
lock. `rail_migrations.applied` is platform metadata, not a business table.
The runner owns transactions: files contain no top-level BEGIN/COMMIT/ROLLBACK
or other transaction-control statements. Quoted procedural bodies retain their
own BEGIN/END. The entire applied prefix is validated before pending SQL runs.
Only `RAIL_MIGRATOR_DATABASE_URL` is used by the migration container. Each
runtime service receives its own role URL. The database's bootstrap role is
`rail_migrator`, database `railway`; DA provisions remaining roles and grants.

The selected digest-pinned database supplies pgvector on Postgres 18. The probe
executes vector arithmetic and `uuidv7()`. It records optional BM25 as failed
when unavailable or not qualified, and selects `builtin`. It never treats an
available extension as evidence that the four-language BM25 smoke probe passed.
F's search implementation consumes `RAIL_KEYWORD_ENGINE=builtin`. Adding BM25
requires its complete specification D 3.10 probe and a platform amendment.

## Offline document assets

Use the exact document dependency extra in `uv.lock`. Provision assets outside
the repository before building, under `RAIL_MODEL_CACHE_ROOT` on the external
drive. `docling-tools models download` from that pinned environment exports the
Docling layout/table models; export BGE-M3 including tokenizer/config and dense
weights. Keep the downloaded upstream licenses. Do this explicitly during asset
provisioning, never in `scripts/dev` or a worker's startup.

The external root contains `docling/`, `bge-m3/` and `offline-assets.json`:

```json
{
  "version": 1,
  "models": {
    "docling": {
      "revision": "2199320848bb9a8a519d22e4b528185a4f9a6f64",
      "license": "CDLA-Permissive-2.0 AND Apache-2.0",
      "files": {"docling/example.safetensors": "REPLACE_WITH_ACTUAL_SHA256"}
    },
    "bge-m3": {
      "revision": "5617a9f61b028005a4858fdac845db406aefb181",
      "license": "MIT",
      "files": {"bge-m3/example.safetensors": "REPLACE_WITH_ACTUAL_SHA256"}
    }
  }
}
```

The example is deliberately invalid until actual filenames/hashes are filled
in. Inventory **every** required file, including layout/table model dependencies
and tokenizers. The document image copies this context and verifies hashes while
building; absent assets fail the build. Hashes prove inventory integrity, not
model capability: parser and embedding owners must still test real inference.
Set parser `artifacts_path` to `DOCLING_ARTIFACTS_PATH`; load BGE-M3 from
`RAIL_MODEL_CACHE_ROOT/bge-m3` with local-only loading. Runtime downloads are
disabled using `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`.
Tesseract's `hun`, `deu`, `eng` language packs are installed at pinned Debian
versions, checked during image build; Q must select the Tesseract OCR engine
explicitly. Docling's default OCR choice is not a platform inference result.

No model cache or real model weights were provisioned by lane P. Test assets
are tiny synthetic byte files in P's tests and cannot be used for inference.
Document image build and full startup remain integration checks on the
configured laptop. Base/runtime image and database checks are separate evidence.

## Licenses and pins

| Dependency / assets | Pin | License / source |
|---|---|---|
| Python | 3.12.15, image digest in Dockerfiles | [PSF](https://docs.python.org/3/license.html) |
| Postgres / pgvector | Postgres 18 / vector 0.8.2, image digest in Compose | [PostgreSQL / PostgreSQL](https://github.com/pgvector/pgvector) |
| Docling code | 2.150.1 | [MIT](https://github.com/docling-project/docling/blob/main/LICENSE) |
| Docling model bundle | revision in example above | [CDLA-Permissive-2.0 / Apache-2.0](https://huggingface.co/ds4sd/docling-models) |
| BGE-M3 | revision in example above | [MIT](https://huggingface.co/BAAI/bge-m3) |
| sentence-transformers | 6.3.0 | [Apache-2.0](https://github.com/huggingface/sentence-transformers/blob/master/LICENSE) |
| pdfplumber | 0.11.10 | [MIT](https://github.com/jsvine/pdfplumber/blob/stable/LICENSE.txt) |
| pypdfium2 / PDFium | 5.15.2 | [Apache-2.0 / BSD-3-Clause, bundled notices](https://github.com/pypdfium2-team/pypdfium2/blob/main/LICENSE) |
| Tesseract / language data | 5.3.0-2 / 1:4.1.0-2 | [Apache-2.0](https://github.com/tesseract-ocr/tessdata/blob/main/LICENSE) |
| libgl1 / GLib | 1.6.0-1 / 2.74.6-2+deb12u9 | MIT / LGPL-2.1-or-later; Debian bookworm packages |
| Web stack | exact direct versions and integrity hashes in package-lock.json | Next.js/React/AI SDK/Radix/Tailwind/Zustand/TanStack/grid: MIT; Vega family: BSD-3-Clause |

Python transitive versions and distribution hashes are in `uv.lock`. Historical
dependencies are optional; `legacy` and `documents` are mutually exclusive
environments. No legacy seed or source file is rewritten. Memory/CPU values in
Compose are starting estimates; a configured full run must measure aggregate
RAM before wider collection. No hosted-model spend is authorized by this lane.

The admin service is digest-pinned pgweb 0.17.0 (MIT), run with `--readonly`,
`--lock-session` and `--no-ssh`, using only `RAIL_ADMIN_RO_DATABASE_URL`.
AD's `infra/admin/` is mounted read-only at `/queries`; load its saved SQL in the
query editor. DA/S must still prove that the database role itself cannot write.
There is no custom admin application. Pgweb stays private on port 8080.

Research: [Compose health and completion gates](https://docs.docker.com/compose/how-tos/startup-order/),
[pgvector images](https://github.com/pgvector/pgvector#docker),
[Docling offline configuration](https://docling-project.github.io/docling/usage/advanced_options/),
[Docling artifact path](https://docling-project.github.io/docling/reference/pipeline_options/).
SQL statement boundaries use [sqlparse](https://sqlparse.readthedocs.io/en/stable/analyzing.html),
with quoted procedure bodies preserved.
[Pgweb's documented flags](https://github.com/sosedoff/pgweb/wiki/Usage)
and [container configuration](https://github.com/sosedoff/pgweb/blob/main/Dockerfile)
define the plain browser deployment.
Ref was unavailable (insufficient credits); official documentation and public
package/registry metadata were used as the fallback. Public metadata was read
without downloading model weights.

## Integrated checkout and import command

The fixed loader follows the plan's package layout: use
`python -m railway_engine seed_import import --manifest prototype/datasets/seed.json`.
The plan's provisional `seed import` spelling is superseded by this executable
package spelling, as with `acquisition.stats collect`. No alias registry is needed.

The default pytest collection is `tests/engine` and `db/tests`. Historical tests
under `tests/` remain available explicitly with the legacy extra; they are not
engine acceptance and the retired scheduler is not revived. Both source packages
remain installable; Compose contexts include only the engine and label compiler.
Use `uv sync --frozen --extra documents --group dev` for E/Q and combined checks.
Processor JSON is wheel package data; public contracts/configuration are mounted
by Compose. The read-only admin browser loads AD's `/queries/queries` templates.

Startup requires the complete migration manifest. Owner subsets are only for
disposable component databases, never a production deferral mechanism. A missing
reserved migration names its owner and file before Docker is invoked.

Container imports use the copied `/app/src` and `/app` roots so component
repository-relative contract/config lookups resolve the mounted `/app` inputs.
The non-editable install supplies the locked dependencies and package metadata.

## Shared environment and image reuse

Docker Compose 2.24.4 or newer is required. The root `compose.yaml` is the only
database recipe: profile `shared` starts just PostgreSQL. By default `scripts/dev`
starts the minimal browser answer path, generates local database values, imports
retained statistics from tracked manifests and mounts the selected provider file read-only.
`./scripts/dev --full` selects the complete worker/offline-document stack and
retains its migration/probe/health sequence. Both activate profile `system`.
`compose.test.yaml` remains an inheritance-only adapter for older tests.

The orchestrator starts the shared server once:

```sh
./scripts/shared up
./scripts/shared status
export RAIL_TEST_POSTGRES_PORT=55430
export RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres
./scripts/check --list  # All runnable scopes, including database and frontend checks.
./scripts/check P
```

Lanes must never start, stop or remove `rail-shared`. Only the orchestrator uses
`./scripts/shared stop`, which refuses active clients/leases and preserves volumes.
Shared PostgreSQL uses loopback-only trust; the system launcher rejects trust.
For lifecycle acceptance only, use the explicit pair `--project rail-shared-benv
--port 55461`. Reaper acceptance sets `RAIL_SHARED_PROJECT=rail-shared-benv`,
`RAIL_SHARED_PORT=55461` and the matching `RAIL_TEST_DATABASE_URL` in its own process.
These overrides cannot retarget arbitrary servers.

Legacy cutover (orchestrator, after all consumers finish):

1. Record the legacy container/volume IDs with `docker ps -a --filter
   label=com.docker.compose.project=rail-shared` and `docker volume ls --filter
   label=com.docker.compose.project=rail-shared`. Keep that evidence.
2. Verify no test clients remain with `SELECT datname,pid FROM pg_stat_activity
   WHERE backend_type='client backend' AND pid<>pg_backend_pid()` on `postgres`.
3. Run `docker compose --env-file /dev/null -f infra/containers/compose.test.yaml
   -p rail-shared stop db`, then the same prefix with `rm -f db`. Do not use `-v`.
4. Run `./scripts/shared up`, then `./scripts/shared status` and P/DA/B/TW checks.
   The canonical service uses `rail-shared_database-data`; the old test volume is
   retained for explicit owner disposition. No automatic data migration occurs.

Build reusable images from clean, committed COPY inputs with existing external
raw/model roots configured (model assets must already be provisioned):

```sh
./scripts/images build --shared --revision HEAD --output /absolute/evidence/images.json
RAIL_IMAGES_MANIFEST=/absolute/evidence/images.json RAIL_POSTGRES_PORT=55458 \
  RAIL_WEB_PORT=3458 ./scripts/dev --full --lane b-env
```

The owner supplies the usual system role URLs/password and backend selection.
No arguments to `dev` retains the browser bootstrap defaults. It selects only
PostgreSQL, the two tool services, API and web; no model-cache/document-image build
is required. `--lane ID` scopes project labels/locking for either startup mode.
Use `--full --lane ID` for the complete worker stack and verified image-manifest
selection described below. The minimal browser path retains its source mounts and
explicit verified `RAIL_RUNTIME_IMAGE` and `RAIL_WEB_IMAGE` inputs; it does not consume a full image manifest.
For the full stack, `RAIL_RUNTIME_IMAGE`, `RAIL_DOCUMENT_IMAGE`, and `RAIL_WEB_IMAGE` are selected by the launcher. Shared manifests pin commit, platform, actual image IDs and input hashes.
Source, dependencies, COPY recipes/ignore rules and verified model manifests are
inputs. A changed source file rebuilds its consuming images; unchanged consumers
reuse shared IDs. An absent image rebuilds under the lane tag; contradictory
provenance refuses. Docker builds retain their normal layer cache. Startup performs
no implicit builds/pulls; the shared command can fetch its missing digest-pinned
Postgres base. `images build --lane ID --output PATH` also supports uncommitted lane
inputs. Unknown COPY syntax fails closed rather than silently omitting inputs.

Cleanup is explicit and bounded:

```sh
./scripts/lane-clean b-env --dry-run
./scripts/lane-clean b-env
./scripts/reap-test-dbs --older-than-hours 24 --dry-run
./scripts/reap-test-dbs --older-than-hours 24
```

Cleanup prints the removal plan before acting. It requires exact repository,
lifecycle, lane and Compose ownership, rechecks identities and refuses foreign
attachments. It removes only exact lane image tags without force. Unknown legacy
resources, shared/system tags, external/plugin volumes and every host bind remain
untouched. There is no prune. Project/image locks live in
`~/.cache/agents/railway-env/locks/`; inspect operations are bounded to 30 seconds,
builds to 900 seconds, and timed-out/interrupted child groups are killed and reaped.

New helper databases retain the existing `migrated_test_database(owners,
default_url)` interface. A JSON database comment records UUID, server creation time
and lane. A session lease on maintenance database `postgres` covers migration,
test execution and safe teardown, including gaps with no target connection. The
old bootstrap lock is retained for compatibility with earlier helpers. Neither
teardown nor reaper forces a drop or terminates connections. Unmarked/malformed,
future or young databases remain. Older helpers' unmarked databases are deliberately
not guessed from their names. `--database rail_test_<32 lowercase hex>` restricts
reaper smoke fixtures; it still enforces age, marker, owner, lease and connection
checks. SQL waits are bounded to five seconds. Return codes: 0 success/no-op,
2 refusal, 1 operational failure. Output never contains DSNs or resolved environment.

Promote a lane service only when another lane needs it or repeated measured use
justifies sharing: propose its canonical definition/profile in root Compose,
owner, health checks, resource limits, port, isolation and consumer procedure in a
PR. Document cleanup exclusion. The orchestrator starts it after merge. Do not
promote mutable application data just to shorten startup. Raw/model storage and
application queues remain separate responsibilities; this tooling never deletes
reading inputs or changes application grants.

References: [Compose replacement semantics](https://docs.docker.com/reference/compose-file/merge/),
[profiles](https://docs.docker.com/compose/how-tos/profiles/),
[PostgreSQL non-forcing drop guard](https://www.postgresql.org/docs/18/sql-dropdatabase.html).


## Portable browser bootstrap

`./scripts/dev --lane <name>` uses root `compose.yaml`; the additional smoke overlay
is loaded only for `RAIL_MODEL_PROFILE=scripted`. Select an existing, verified
runtime/web image pair. The runtime environment is reused with read-only tracked
source/config mounts; a changed web build needs a matching verified web image.
No document/model-host container is required. Bootstrap has no packet directory
or executable-loader dependency.

The owner sets `RAIL_RAW_ROOT` to the retained hash store on the external drive and
`RAIL_EXTERNAL_DRIVE_MARKER` to its marker (defaults: `<data-root>/raw`
and `<data-root>/README.md`, where `<data-root>` is `RAIL_DATA_ROOT`, default `~/railway-data`). Containers use `/root/railway-data/raw` and `/root/railway-data/README.md`.
The packaged `railway_engine/bootstrap/demo-captures.json` names all six original
captures. Optional `RAIL_CAPTURE_MANIFEST` is a data-only JSON override with the
same schema and supported dataset mappings. All bytes/structures/catalogue counts
are checked before publication. Imports use current database time and preserve the
old batch time only as provenance. Publication runs through the acquisition role,
then the explicit demo catalogue acceptance records one stable audit receipt.
`python -m railway_engine bootstrap load` exposes the same operation using
`RAIL_MIGRATOR_DATABASE_URL`, `RAIL_DEMO_ACQ_DATABASE_URL`, the raw/marker paths and
`RAIL_DEMO_RESULT` for the resulting JSON. Use independent autocommit connections
when calling `load_retained` directly.

Model selection is independent of `RAIL_RUNTIME`. Set `RAIL_MODEL_PROFILE` explicitly:

- `scripted`: labelled synthetic smoke provider; no live calls or course claims.
- `hosted`: `RAIL_HOSTED_ENV_FILE` accepts `RAIL_HOSTED_API_KEY` or `OPENAI_KEY`.
  Public defaults remain Luna/low. Endpoint/model/revision overrides are process
  settings, not arbitrary fields from the key file.
- `course`: `RAIL_COURSE_ENV_FILE` accepts `RAIL_COURSE_BASE_URL`,
  `RAIL_COURSE_API_KEY`, `RAIL_COURSE_MODEL`, `RAIL_COURSE_MODEL_REVISION`,
  `RAIL_COURSE_SERVER_REVISION`, `RAIL_COURSE_TEMPLATE_REVISION`,
  `RAIL_COURSE_INPUT_TOKEN_UPPER_BOUND`, and `RAIL_COURSE_ALLOW_HTTP`.
  Endpoint, key, model and positive input bound are required. Bounds are configured,
  not measurements; the gateway checks the actual serialized request conservatively.
  HTTPS is default. `RAIL_COURSE_ALLOW_HTTP=1` permits HTTP only to the exact configured
  course endpoint. Redirects remain forbidden; HTTPS verification remains enabled.
  The owner sets up the VPN; qualification runs inside Docker to test that route.

Only the selected process reads its file. File content is never sourced or expanded.
Recognized duplicate keys, malformed quoting and files over 64 KiB refuse safely.
Explicit process values, including empty values, win. With no explicit selection,
legacy hosted-file selection or synthetic mode emits a migration notice.

Live startup requires explicit `RAIL_MODEL_BUDGET_SCOPE`,
`RAIL_MODEL_SCOPE_CAP_MICRO_USD` and `RAIL_MODEL_RUN_CAP_MICRO_USD`.
The run cap must fit within the scope cap and the SQL 500000-micro-dollar ceiling.
Public `config/models/rates.json` selects the rate card by `RAIL_MODEL_PROFILE`;
its hosted entry points to `gpt-6-luna.rate.json`. The course entry points to `course.rate.json`: the lead confirmed no charge to the
course team on 2026-11-16. Its zero-only course template binds to the configured
model when loaded; hosted and paid cards still require exact identity matches.
Calls and zero spend remain in the ledger; count/time bounds remain enforced.
Course zero rates require a nonempty `no_charge_basis`; unknown rates never mean free.
With both entries configured, switching profile needs only `RAIL_MODEL_PROFILE`
and qualification. `RAIL_MODEL_RATE_CARD` remains an optional explicit override;
it must match the selected profile/model and never silently falls back to defaults.
The launcher mounts the selected public card read-only for container consumers.
Batch roles retain their separate settings and queues.

Startup checks the selected identity through `bootstrap profile-check --record PATH`
in the API container, without model calls or credential output. The host checks
saved attempts against the ledger and rejects unresolved work before admitting a
new qualification run. The container's `bootstrap qualify --profile NAME` then
admits and closes its own run; it requires the host-generated identity preflight.
`models qualify --live --profiles NAME --workspace-id ID --agent-run-id ID --out DIR`
remains available for an already admitted run. Its live checks must include
`named_tool_choice,forced_final,forced_route,usage_fields,repeat_prefix`.

Qualification v2 binds endpoint/model/server/template/settings/prompt identities,
configured limits, outcomes and both fresh repeated-prefix attempts. This is
text/tool qualification, not full capability certification: images and untested
features stay null; concurrency is locally limited to one. Unknown server/template
revisions require qualification on every startup. Failure writes a separate record;
only successful qualification atomically replaces the active record. Missing or
stale records cannot make API readiness green. Unresolved starts or missing usage
require operator reconciliation, with no automatic provider retry.

Check this lane with `RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres
./scripts/check BS` (environment assignment and command on one shell line).
Docker cases are `uv run python tests/engine/BS/docker_smoke.py --case
retained|profiles|failures|portability|system`, selecting one case per invocation.
System defaults to synthetic providers; `--live --profile hosted|course` needs owner
configuration and separate authorization to spend. Screenshots go to external lane
storage; logs and JSON are small text evidence. After acceptance, run
`./scripts/lane-clean b-bootstrap --dry-run`, then `./scripts/lane-clean b-bootstrap`.
This never stops or removes `rail-shared`.
