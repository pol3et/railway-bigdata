# Railway evidence engine

The default runtime is the new `railway_engine` Python package, Postgres 18 with
pgvector, and a Next.js web app. `./scripts/dev` is the local startup command.
The first browser path compares native railway statistics using frozen evidence,
checked numbers, a stored chart and a source inspector. The stream supports reload,
explicit stop, interrupted-run reconciliation and retry with saved results retained.

The course assignment remains in `TASK.md` and `task.png`. `src/railway_lakehouse/`,
`prototype/`, the seed and original captures remain historical references and
baseline inputs. SQLite is not the canonical store. The MinIO/scheduler default
has been retired. Historical dependency extras remain available explicitly.

## Local checks

Use Python 3.12.15. From this worktree:

```sh
uv sync --python 3.12.15 --frozen
./scripts/check P
```

`./scripts/check <LANE>` runs only `tests/engine/<LANE>/` and that lane's SQL
checks, when present. SQL checks require `RAIL_TEST_DATABASE_URL` and roll back.
`./scripts/check-contracts` runs lane C's contract tests after integration.
Neither command downloads model weights. Dependencies are resolved in `uv.lock`;
web dependencies and AI SDK protocol version 6 are pinned in `web/package-lock.json`.

## Starting the configured laptop

For a clean laptop, follow [QUICKSTART.md](QUICKSTART.md). It builds verified
images and starts from a small source-data bundle, without an external drive or
model weights.

With the T9 drive mounted and dependencies installed, select verified runtime and
web image references through `RAIL_RUNTIME_IMAGE` and `RAIL_WEB_IMAGE`, then run:

```sh
RAIL_MODEL_PROFILE=scripted ./scripts/dev
```

Open http://localhost:3000. Startup uses tracked bootstrap code and the packaged
eight-capture manifest. It verifies the retained originals on the external raw store,
publishes through `acq_writer`, and audits catalogue acceptance. Repeating startup
reuses the captures and readings. No network collection or extra raw copy is made.
The default path starts the database, evidence/workspace services, API and web;
worker startup remains a separate `--full` operation.

Ask: “Compare annual rail passenger-km in Hungary and Austria from 2010 to 2014;
show both series and each country's change.” The smoke mode runs the real
statistics/tool path with a synthetic provider and displays “Scripted model · no
real model call”. It is not live model qualification.

Questions without dates, such as “Freight in Austria over years”, use the full
published range for the selected country and native frequency. The answer states
that range explicitly; missing periods remain gaps rather than being interpolated.

For a live profile, explicitly select `RAIL_MODEL_PROFILE=hosted` or `course`.
Supply the corresponding owner-managed file path (`RAIL_HOSTED_ENV_FILE` or
`RAIL_COURSE_ENV_FILE`) and all three budget variables:
`RAIL_MODEL_BUDGET_SCOPE`, `RAIL_MODEL_SCOPE_CAP_MICRO_USD`, and
`RAIL_MODEL_RUN_CAP_MICRO_USD`. Startup preserves these caps. Hosted defaults are
`gpt-6-luna` with low reasoning effort. The course file must supply its endpoint,
model, key and configured input bound. Public `config/models/rates.json` routes
the selected profile to its reviewed rate card; hosted uses the existing Luna card.
The course entry uses the lead-reviewed zero-charge basis, bound to the configured
course model. Calls remain recorded; count and time limits still apply. Plain HTTP
requires explicit course opt-in and is off by default. Change `RAIL_MODEL_PROFILE`
and run startup for qualification. `RAIL_MODEL_RATE_CARD` is an optional explicit override and must
match the selected profile and model. Startup qualifies inside the API container.
There is no automatic fallback or retry after an unresolved provider attempt.

The launcher never reads model key files. Only the selected consuming process
loads one, through a read-only mount. No repository environment file is discovered.
Unset local database credentials are generated once into
`~/.local/state/railway-engine/dev-db.env` with mode 600; explicit values win.
Runtime logins are non-superuser. Only database and web ports bind loopback.

See [the configuration runbook](infra/config/README.md#portable-browser-bootstrap)
for owner setup, qualification limits, data overrides and lane cleanup.

## Try the demo

On the prepared laptop with T9 mounted and verified images built for this checkout:

```sh
RAIL_HOSTED_ENV_FILE=/absolute/path/to/your/key-file ./scripts/demo
```

Open http://localhost:3000 and try the Hungary/Austria question above. The key-file
path is required; the wrapper never opens it. This starts hosted `gpt-6-luna` with
low effort, budget scope `demo-2026-11-16`, a $0.50 scope cap and $0.04 run cap.
Stop with `./scripts/demo stop`; saved reports remain available after restarting.
It owns only the `b-demo` stack, using ports 3000 and 55411.

Preparation uses `scripts/images build --lane b-demo --output output/demo-images.json`
with `RAIL_RAW_ROOT` and `RAIL_MODEL_CACHE_ROOT` configured on T9. Rebuild after
changing image inputs. `RAIL_IMAGES_MANIFEST` can select another verified manifest.
## Contributions

| Contributor | Work and evidence |
|---|---|
| Lev | Ported the Eurostat electrification profile ([#2](https://github.com/pol3et/railway-bigdata/pull/2), merged), saved-news and native document parsing ([#3](https://github.com/pol3et/railway-bigdata/pull/3), in review), and isolated legacy Office conversion ([#4](https://github.com/pol3et/railway-bigdata/pull/4), in review). Fixed the QA021 producer-heartbeat and publication race; the full RL suite passed 587/587 at the tested revision. Verified the [clean WSL quickstart](docs/LEV_QUICKSTART_CHECK.md) with an opened Eurostat citation and publication of all nine supported PDFs. The second document question timed out. Completed the 32-question live testing round (5 Fine, 27 findings, no skipped questions) on a locally qualified NVIDIA profile; findings and screenshots recorded separately. Prepared the initial safety and LLMOps review and defense notes; frozen measurement and before/after safety figures remain pending. |
