# Stream and browser answer path

From an installed worktree on the configured laptop:

```sh
COMPOSE_PROJECT_NAME=b-xweb RAIL_POSTGRES_PORT=55457 RAIL_WEB_PORT=3457 RAIL_RUNTIME=engine ./scripts/dev
```

Open http://localhost:3457. The launcher checks `<data-root>/README.md`, migrates a fresh
volume, provisions local roles, imports verified retained statistics and accepts
reference bindings. Original captures stay at `<data-root>/raw`.
`RAIL_CAPTURE_MANIFEST` and `RAIL_DEMO_LOADER` override the default i-w2 manifest
and i-w4 loader in the workstation's railway-design packet. There are no fetches,
second raw copies, document weights, workers or reaper in this selected path.

Ask: “Compare annual rail passenger-km in Hungary and Austria from 2010 to 2014;
show both series and each country's change.” The saved line tile includes exact
values and period-change summaries. Click a bound answer number or chart point to
open its pinned capture. A derived value lists both endpoint observations.
Requesting HU 2010–2023 refuses its missing/suppressed endpoint. Layout editing,
report authoring, undo, and document viewers are not in this version.

`RAIL_RUNTIME=engine` imports only `runtime_adapter.py` →
`railway_engine.runtime.loop.run_turn`. `scripted` uses the same real storage/tools
with deterministic demonstration steps. With `RAIL_HOSTED_ENV_FILE` set, the launcher mounts that file read-only into the
API container and uses the shared settings loader, with the public Luna/low defaults
in `infra/config/hosted.dev.env.example`. Reviewed rates and ledgered qualification
are prepared automatically; qualification and browser turns share a $0.30 cap in
`b-xweb-live`. No credential file is sourced, copied or printed.

When no hosted configuration is set, the browser displays “Scripted model · no real
model call” and the local engine demo uses **RL's scripted provider transport** from its smoke
support. This is explicitly synthetic model usage, zero provider spend, and no
real model call. Qualification and live-provider evidence remain separate.

Local values are generated once into `~/.local/state/railway-engine/dev-db.env`
(mode 600). Explicit environment settings win. Runtime needs API, AGENT, EVIDENCE
and WORKSPACE database URLs plus trusted `RAIL_DEMO_WORKSPACE_ID`,
`RAIL_DEMO_USER_ID` and `RAIL_PUBLIC_ORIGIN`. API inherits app_rw/result reader and
agent writer because the merged RL gateway records its tool/model calls on that
connection. Producer control uses a separate agent login. No superuser runtime.

POST `/api/conversations` bootstraps stable request-derived conversation/report IDs.
POST `/api/chat` uses the canonical chat schema, same-origin protection and a 128KiB
body cap. A duplicate request replays; changed body or another active turn conflicts.
GET `/api/reports/{id}` is a coherent journal snapshot with per-run high-water cursors.
GET `/api/runs/{id}/details` returns the owning user's saved approval outcome,
ledger model IDs and settled or outstanding reserved costs, plus named host guards.
Snapshots retain these receipts under `run_details`, keyed by run ID. The browser
uses the receipts to resolve an approval's waiting state after a decision, including
a report reload. Guard receipts describe checks applied or blocked; an applied
source-isolation instruction does not claim that an attack was detected.
GET `/api/runs/{id}/events?after_seq=N` tails the durable journal. SSE numeric `id`
contains sequence; JSON `id` preserves the semantic part identity. Protocol 6 framing
is tested against pinned AI SDK 6.0.332. Disconnect detaches only the subscriber.
POST `/api/runs/{id}/cancel` stops explicitly. GET run `/display` resolves bound
segments; GET `/api/evidence/{id}?run_id=...` reads only that run's selected captures.

Producer heartbeats lock the lease control row independently of the agent-run row
held by guarded evidence publication. Terminal operations still serialize with
publication and deactivation of the lease. The result/widget write and commit guards
retain the parent fence without locking the independently changing heartbeat row.
Repeatable-read transactions use the visible heartbeat conservatively and cannot
publish once that snapshot is too old. Renewal requires the current token,
an active run and an unexpired 15-second lease and turn deadline.

A 45-second deadline includes the engine's six-second finalization reserve.
Heartbeats occur every three seconds; fifteen seconds without one expires the
producer. The run-row lock serializes control transitions and all result/widget
commits. On interruption, committed widget versions are materialized into the
journal before one failed/partial terminal event. Tools/models are never resumed.
Known or unknown model reservations remain with the gateway ledger.

Checks and real-data browser rehearsal:

```sh
RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres RAIL_TEST_POSTGRES_PORT=55430 ./scripts/check ST
./scripts/check U
RAIL_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55430/postgres ./scripts/check P
.venv/bin/python tests/engine/ST/browser_smoke.py --cases happy,refusal,reload,cancel,restart,error-retry
```

The browser harness recreates only b-xweb's API for explicit delay/failure tests.
`RAIL_SCRIPTED_DELAY_MS` and `RAIL_SCRIPTED_FAULT=once-after-widget` default off.
Screenshots and sanitized events are under `~/.cache/agents/pytest/eng-xweb/`.

Clean only this lane's services and database volume:

```sh
docker compose --env-file /dev/null -p b-xweb -f compose.yaml -f src/railway_engine/api/stream/compose.scripted.yaml down -v --remove-orphans
```

Never start, stop or remove `rail-shared`; tests create/drop uniquely named databases.
