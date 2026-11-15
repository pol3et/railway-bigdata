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

With the T9 drive mounted and dependencies installed, start the answer path:

```sh
./scripts/dev
```

Open http://localhost:3000. Startup selects database, migrations, the evidence and
workspace tool servers, API and web. It imports the retained statistics through the
i-w4 loader, verifies their hashes and accepts the reference catalogue once. It
uses the original T9 raw root, without another capture copy or network collection.
Workers and the reaper remain excluded until their health command exists.

For the isolated browser lane, the tested command is:

```sh
COMPOSE_PROJECT_NAME=b-xweb RAIL_POSTGRES_PORT=55457 RAIL_WEB_PORT=3457 RAIL_RUNTIME=engine ./scripts/dev
```

Ask: “Compare annual rail passenger-km in Hungary and Austria from 2010 to 2014;
show both series and each country's change.” This returns one line chart with its
calculated summary and bound period changes. The country gap is visual.

Unset local database credentials are generated once into
`~/.local/state/railway-engine/dev-db.env` with mode 600; explicitly set variables
win. Runtime logins are non-superuser. For a live model, pass the owner-managed file through the shared loader:

```sh
RAIL_HOSTED_ENV_FILE=<home>/orca/workspaces/railway-bigdata/main/local.env ./scripts/dev
```

The file is mounted read-only into the API container; the shared model settings
loader consumes it there. The launcher uses the public defaults in
`infra/config/hosted.dev.env.example`: `gpt-6-luna`, low reasoning effort. It installs
the reviewed rate card and performs or reuses ledgered qualification. Qualification
and turns share the `b-xweb-live` budget scope, capped at $0.30. Without hosted
configuration, the engine uses RL's scripted provider and the browser visibly says
“Scripted model · no real model call”. No repository `.env`
is discovered. Only database and web ports are published on loopback.

`RAIL_RUNTIME=scripted` selects the deterministic ST runtime; `engine` imports
`railway_engine.runtime.loop.run_turn`. Reports, edits, undo and general document
viewers remain outside this first path. See
[src/railway_engine/api/stream/README.md](src/railway_engine/api/stream/README.md)
for endpoints, replay, checks, data overrides and cleanup.
