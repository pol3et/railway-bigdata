# Parser checks and RAM — 17 November 2026

`scripts/check-parsers.cmd` now runs the **light** profile. The default does not
mount or load BGE-M3, even when the model cache is already present.

| Profile | Parser RAM limit | Database RAM limit | Parser CPUs | Local model tests |
| --- | ---: | ---: | ---: | --- |
| Light (default) | 2 GiB | 512 MiB | 1 | Explicitly deselected |
| Full (`--full`) | 6 GiB | 512 MiB | 2 | Included |

These are runtime container limits, not a cap on Docker Desktop, its Linux VM,
image builds or other applications. Runtime memory and swap limits are equal.
The latest sealed installed Linux light run peaked at 1,277.61 MiB within the
2,048 MiB parser cap. This cgroup lifetime high-water mark includes file cache and
excludes the database, VM and image build. It does not establish a whole-WSL RAM
reduction. The test database stopped successfully.

## Commands

```powershell
# Normal development checks; no large local embedding model
.\.venv\Scripts\python.exe scripts/launch_parser_checks.py

# Focus only on news (also available as scripts/check-news.cmd)
.\.venv\Scripts\python.exe scripts/launch_parser_checks.py --scope N

# Statistics unit + isolated database checks, without embedding weights
# Also available as scripts/check-stats.cmd
.\.venv\Scripts\python.exe scripts/launch_parser_checks.py --scope A

# Explicit full acceptance with the real pinned local model
.\.venv\Scripts\python.exe scripts/launch_parser_checks.py --full
```

The matching interactive full launcher is `scripts/check-parsers-full.cmd`.
Full mode detects `../parser-model-assets` or accepts `--model-cache PATH`.
An explicit model cache requires `--full`; it is never silently mounted in light
mode. No remote provider or API key is needed for these changes.

Light mode labels tests requiring `real_embedder` as `local_model` and selects
`-m 'not local_model'` for F. Currently three tests are deselected: real passage
ranking, multilingual local inference, and local tokenizer/truncation validation.
All other F tests remain selected, including the invalid-revision guard. The
canonical `./scripts/check F` still runs every F test; only this convenience
launcher's explicit light profile narrows the selection.

Light reports contain `test_profile=light`, `excluded_markers=[local_model]` and
`full_acceptance=false`. They must never be presented as full acceptance. Full
acceptance requires `--full`, all six convenience-runner scopes (A/E/N/F/R/C),
and every scope passing. This does not replace additional touched-scope Q/ED
acceptance required by the handoff. The runner now hashes statistics profiles,
retained fixtures/oracles and database migrations along with source/tests.

## Other resource changes

- Scopes remain sequential. Compose operations are limited to one at a time.
- CPU/thread settings restrict the parser to one normal worker CPU and one
  OpenMP/MKL thread; tokenizer parallelism is disabled.
- PostgreSQL uses 64 MiB shared buffers, 4 MiB work memory, 32 MiB maintenance
  work memory, 40 connections and no parallel query workers in this test setup.
- Frozen Python dependencies are installed before source is copied, so source
  edits no longer invalidate the expensive dependency layer. uv builds/installs
  use one worker, with at most two concurrent downloads. These are supported
  [uv concurrency settings](https://docs.astral.sh/uv/reference/environment/).
- Parser containers use an init process to reap child processes. Shutdown still
  stops only the isolated test database; no unrelated Python/Docker/WSL workloads
  or machine-wide settings are changed.

Docker implements the configured service budgets through its
[Compose resource settings](https://docs.docker.com/reference/compose-file/services/#mem_limit).
The installer and cache changes reduce repeated build work; they do not impose a
BuildKit VM memory limit.

## Logs and validation

New runs write to `output/evidence/parser-checks/light/` or `full/`; earlier Task 1
receipts remain untouched under `output/evidence/parser-handoff/task1/`.
Where Linux cgroup counters are available, reports include the configured memory
limit and container lifetime peak in MiB. That peak includes file cache, is
cumulative across scopes, and does not measure Docker Desktop's total RAM.

Executed lightweight validation:

- Six new regressions failed before the change; eight launcher/resource tests
  pass after the fix.
- Actual F collection: light selects 31/34 tests with three explicit deselections;
  full selects all 34. No model was loaded for this collection check.
- Docker Compose resolves the light limits to 2,147,483,648 / 536,870,912 bytes
  for parser/database; full resolves to 6,442,450,944 / 536,870,912 bytes.
- Evidence: `output/evidence/parser-memory-2026-11-17/`.

The previous 271-pass Task 1 receipt describes the accepted parser/runtime before
these tooling changes. Parser runtime, extraction logic, contracts, migrations,
locked dependencies and model assets are unchanged. A new Linux run is still
needed to validate the tighter budgets and measure their actual peak memory.

## Current combined legacy check (18 November)

`scripts/check-legacy-complete.cmd` reuses the pinned local test environment with
offline locked synchronization. It runs E/N/F/R/C/J/JS/Q/TF/K sequentially in the
light profile, then stops the DB. Only afterward it qualifies actual isolated PDF
exports and the installed safeguards. Each converter is capped at 512 MiB/one CPU;
PDF replay has a 1 GiB container cap and a 768 MiB child address-space bound.
No embedding cache is mounted, no provider is called. LibreOffice image builds
are outside those runtime caps. The current combined result is pending.
