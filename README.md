# Railway evidence engine

The default runtime is the new `railway_engine` Python package, Postgres 18 with
pgvector, and a Next.js web app. `./scripts/dev` is the local startup command.
This platform scaffold is wave zero: service implementations and the ordered
migration manifest arrive from their owning lanes. Startup fails until those
components and provisioned offline assets are present. A healthy full stack is
not claimed by this scaffold.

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

The owner supplies connection strings and model settings through the environment.
Scripts do not read `.env` files. Set `COMPOSE_PROJECT_NAME=eng-p` for this lane;
the only published host port is Postgres at `127.0.0.1:55411`. Web, API, tools and
the read-only browser stay on the private Compose network. This lane adds no
additional host listeners.

Before startup, provision existing directories on the mounted external drive:
`RAIL_RAW_ROOT` for original and derived captures, and `RAIL_MODEL_CACHE_ROOT` for
versioned offline Docling and BGE-M3 assets. The mount marker defaults to
`<data-drive>/README.md`; deployments may set `RAIL_EXTERNAL_DRIVE_MARKER`. Both configured
roots must resolve under that marker's directory, including through symlinks.
An `offline-assets.json` inventory records immutable model revisions, licenses and
SHA-256 hashes. See `infra/config/README.md` for its format and component contracts.
The document image copies this verified model cache at build time, installs
Tesseract `hun+deu+eng`, and runs in offline mode. Startup never fetches weights.

Supply `RAIL_POSTGRES_PASSWORD`, `RAIL_MIGRATOR_DATABASE_URL`,
`RAIL_JOB_DATABASE_URL`, `RAIL_EVIDENCE_DATABASE_URL`,
`RAIL_WORKSPACE_DATABASE_URL`, `RAIL_API_DATABASE_URL`, and
`RAIL_ADMIN_RO_DATABASE_URL`. Also set `RAIL_JOB_BACKEND` to J's tested backend
selection; the platform does not assume its custom runner passed. Container URLs use host `database`, port `5432`;
host-side checks use port `55411`. Database names and role provisioning must match
the migrations. Keep the migrator connection out of runtime services.

```sh
export COMPOSE_PROJECT_NAME=eng-p
./scripts/dev
```

Startup checks the external drive and assets, starts Postgres, probes extensions,
applies only the files in `contracts/migrations.json`, and waits for required
service health. Each migration commits with its checksum in a separate platform
metadata schema. Optional BM25 remains disabled unless its complete day-one probe
passes; the shipped database image uses the explicitly named `builtin` fallback.
The extension probe emits a JSON pass/fail record. Model roles, qualification and
spending limits belong to the model gateway; this scaffold makes no model calls.

Inspect services without printing resolved environment configuration:

```sh
docker compose --env-file /dev/null -p eng-p ps
```

Stop without removing stored database evidence:

```sh
docker compose --env-file /dev/null -p eng-p down
```

Disposable lane test volumes may be removed with `down --volumes` after checking
the project name. Database files use a Docker volume for this checkpoint; raw
captures live on the external drive only. Memory limits are starting estimates,
not measurements. Do not start long-running collection as a platform check.
