# Job component

J supplies the synchronous `Jobs` service, `Worker`, standalone `python -m railway_engine.jobs` command, registry loader and `0021d_job_reference.sql`. Component owners supply their own processor manifests and handlers; no acquisition or document handler is copied here.

Runtime dependencies tested: Python 3.12.15, psycopg[binary] 3.3.9, PgQueuer 2.0.0, jsonschema 4.26.0. P owns dependency pins and central command discovery. S owns runtime grants. Apply J's migration after DA and the earlier manifest entries, as `migrator`; it assumes the `data_owner` role. Run `register` with the migration/registry identity. Do not grant registry writes to model-facing services.

## API and invariants

Construct `Jobs(dsn, backend='thin-ledger'|'pgqueuer', budget=gateway.room_left)`. The default backend comes from `RAIL_JOB_BACKEND`. Use immutable `JobContext(workspace_id, request_id, user_id=None, conversation_id=None, agent_run_id=None, turn_id=None, root_run_id=None)` for submit, launch, wait, retry and cancel. Conversation overrides must agree with that context. Worker connections are trusted service connections; public callers never choose a workspace from model arguments.

- `submit(processor_key, payload, priority_class, parent_run_id=None, conversation_id=None, *, context, host_key=None, cost_estimate_micro_usd=0)` returns `{run_id, duplicate_of}`.
- `launch(flow_key, job_key=None, params=None, trigger='manual', requested_by='system', conversation_id=None, turn_id=None, *, context)` returns a root UUID. Register jobs using `register_job(flow_key, job_key, processor_key, params)`. Flow identity includes workspace, conversation, flow/job and params. Put refresh windows/config revisions in params. Repeated identical active/succeeded launches reuse their root. Aggregate roots have the first job's required processor and reserved `flow` queue; they never consume worker capacity.
- `wait(run_id, timeout_s, *, context)` returns `{status, result}`, follows retry attempts and uses bounded polling. `events(context, after_seq=0, root_run_id=None, limit=1000)` is durable replay. Every event also sends a sequence-only `ops_run_event` notification. Notifications are wakeups, never the data source. Event insertion serializes sequence allocation through commit to prevent cursor gaps.
- `retry(run_id, *, context)` is audited and idempotent by scoped request ID. An explicit retry can add one attempt beyond the automatic cap. Failed flow retries recreate failed units without repeating successful units. `cancel(root_run_id, *, context)` cancels queued/held descendants and requests cancellation of running handlers.
- `claim(worker, lanes=[...], queue_keys=[...], min_priority=0)`, `heartbeat`, `complete`, `fail`, `reap` and `release_held` are worker operations. Claims honor processor/host capacity, a shared token bucket, due times and separate role queues. One local doc/embed operation runs at once. Express workers use priority 100 and explicit interactive queues. Batch model work reserves one host slot for interactive work; a single-slot provider admits no batch model work.

G's `room_left(role)` supplies integer micro-dollar `money_left` (null for course with no monetary cap), `calls_left_today`, and `state`. Missing integration fails closed and holds model work. This read is an admission hint: G must still reserve atomically before a provider call. Jobs makes no model calls, maintains no spend/cache ledger, and cannot replace G's budget-race tests. The standalone CLI intentionally holds model jobs until the platform supplies that port when constructing workers. The integration suite exercises G's real hosted and course budget ports under S's job_runner grant on both transports.

## Handler publication

A handler is `module:function(ctx, payload) -> result`. Compute, fetch and stage immutable files before entering a short publication transaction. `ctx.publish(result, write=lambda connection: ..., continuations=[...])` fences the lease, commits handler database effects and success in the same transaction. Use the group's authorized writer functions on that connection. A handler with no domain effects may return its result directly. Publishing effects with a different connection would break the atomicity contract and is not supported. Each component must supply duplicate-effect and killed-publication tests.

`ctx.request` retains original attribution, including request ID. `ctx.progress(stage=..., done=..., total=..., unit=...)` accepts bounded metadata vocabulary. Raise `JobError(code, retry_after=seconds_or_http_date)` for classified errors. Undeclared/unclassified errors fail finally. Do not put fetched text in event fields. Worker processes are spawned, heartbeated and terminated on timeout/cancellation; a killed worker is recovered by lease reaping. Network restrictions are enforced by P's worker/container setup, according to each manifest's declaration.

## Registry and transport

Manifests have the frozen processor fields plus `queue_key`. Schemas are closed JSON objects; `test_ref` is `{duplicate: 'tests/...::test_name', killed: 'tests/...::test_name'}`. `event_fields` names result metadata fields. Model templates must include `{role_label}`, `{prompt_version}`, `{model_id}`, `{input_digest}`. The loader adapts event fields to DA's JSON object, serializes the two test references losslessly into DA's text column and maps an omitted concurrency cap to 2147483647. Re-registering a version is a no-op only if its manifest is identical.

`load_manifests` takes explicit component paths. `jobs conformance <manifests> --root <repository>` actually runs both owner test references. The registry does not claim their correctness merely because references exist.

PgQueuer uses `job_queue` for its four internal tables; these are not business tables. `install_transport()` installs them and reconciles existing queued domain rows, supporting a switch from thin-ledger. Enqueue is transactional with the domain row. Library dequeue commits before locking the domain row to avoid an inverted lock order with cancellation; a crash between these steps is recovered by the library's five-minute heartbeat timeout. Ops remains authoritative for attempts, retries, events and results. The library's delivery acknowledgement is not a second domain outcome.

Official reference used: [PgQueuer drivers](https://janbjorge.github.io/pgqueuer/reference/drivers/). The synchronous adapter drives the installed library query API over psycopg, without another background event loop.

## Commands

Supply connection values through the environment, never a file read by this component. The CLI uses `RAIL_JOB_DATABASE_URL`, `RAIL_JOB_BACKEND`, `RAIL_WORKSPACE_ID` and optionally `RAIL_USER_ID`.

```sh
PYTHONPATH=src .venv/bin/python -m railway_engine.jobs install-transport
PYTHONPATH=src .venv/bin/python -m railway_engine.jobs register path/to/component/processor.json
PYTHONPATH=src .venv/bin/python -m railway_engine.jobs launch documents --job document_parse --params '{}'
PYTHONPATH=src .venv/bin/python -m railway_engine.jobs worker --lanes cpu --queues cpu --min-priority 100
PYTHONPATH=src .venv/bin/python -m railway_engine.jobs reaper
```

Planner scheduling, UI/admin HTTP routing and production composition belong to later/platform lanes. The reaper runs every 30 seconds; it does not schedule collection.

## Wave-zero integration

P now pins PgQueuer 2.0.0 and loads `jobs.cli:main`; both
`python -m railway_engine.jobs ...` and
`python -m railway_engine component jobs ...` use the same command parser.
The harness uses C's manifest through P's runner with DA/DB/DC/J selected in
manifest order. `RAIL_TEST_DATABASE_URL` selects the disposable test server;
a unique database is created and dropped per session. `./scripts/check J`
also runs `db/tests/J/reference.sql` through its pytest harness. Set
`RAIL_JOB_BACKEND=thin-ledger` and `pgqueuer` for the two acceptance passes.
Budget acceptance uses G's Gateway.room_left and PostgresLedger with synthetic reservation/release entries; no provider calls occur.
