# Scheduled statistics refresh

The timer queues the existing `stats_refresh` discovery flow for one registered
Eurostat source. Discovery and fetch workers retain the grouping owner's exact
data/TOC/DSD handoff. Parsing requires the sealed input manifest; the scheduler
does not construct manifests or call the synchronous collector.

One row lock covers launch, checkpoint metadata and cursor advancement in the
same transaction. A refresh-local `Jobs` subclass binds the public `connection()`
port to this transaction, so the existing `launch()` transaction is a savepoint.
No jobs or acquisition implementation is patched. A future public
`Jobs.launch(..., connection=db)` can replace this small adapter.

Windows are UTC instants derived from 11:30 and 23:30 Brussels local time.
Latest-window catch-up records the number of skipped slots, excluding the one
launched. UUID5 request identity includes workspace-qualified job key and UTC
window. An active/held previous root prevents backlog growth. Failed/cancelled
windows remain recorded; retries belong to Jobs, and subsequent windows can run.

Setup pins grouping's `spec_digest` and the parser's public
`configuration_digest(dataset)`/`VERSION`. Definition, file, recipe or cursor
drift pauses or refuses the transaction. Recorded schema/grouping failures pause
the next tick persistently. `pause` prevents subsequent launches; it does not
cancel already queued work. `resume` requires matching pins and acknowledges
prior recorded failures. Inspect and repair the cause first. A revision change
requires the previous schedule to be paused and all work drained. Returning to
an old revision also requires the other revision paused and drained.

`health` means a matching installed definition and heartbeat less than 75 seconds
old. It does not assert fresh evidence. `status` reads the latest 40 scheduled
windows, requires every pinned dataset and all grouped inputs, and reports
capture/publication clocks separately. Publication freshness additionally needs
the successful root, exact capture-to-edition association and pinned published
reading. Revalidation can advance the capture clock while retaining the original
publication date. An older success outside the bounded history is reported as
unknown, never inferred fresh. Human-review corpus capacity is explicitly zero.

PR 3 integration must preserve or replace these public ports together:
`source_specs()`, `StatisticsGrouping(spec, source_id).spec_digest`,
`configuration_digest(dataset)`, and queued discovery `{source_id, window}` with
an ISO UTC window. If PR 3 adds a recipe object/digest, expose it through this
public snapshot boundary and revise the installed job after draining; do not
read profile files or reinterpret its dispatch windows in the scheduler.

Checks: `./scripts/check RF -q`; fixture proof:
`python tests/engine/RF/smoke.py controlled --output /absolute/evidence/path`.
The harness blocks Python sockets and uses C libpq only for the isolated local
test database. Recorded inputs identify passenger extracts, synthetic metadata,
and synthetic freight explicitly. No fixture replay counts as a live window.
