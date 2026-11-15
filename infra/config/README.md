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
