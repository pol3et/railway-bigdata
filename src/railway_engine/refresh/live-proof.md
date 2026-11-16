# T66 two real-window proof — orchestrator only, not executed by this lane

Use the dedicated `rail-b-refresh` stack, database host port **55483**, and a
runtime image containing this commit. Never use the demo stack or manage the
shared database on 55430. The owner supplies environment credentials; do not
read an env file or print connection values. No hosted models are required.

Before activation, integrate PR 3 and rerun RF/BG/J/C checks if its public recipe
or dispatch interfaces changed. Both workers and the timer must use the same
source/config/code revision. Provision/migrate the dedicated stack using the
platform owner's procedure and run its `jobs-setup`. The commands below assume
that stack is already provisioned; they do not create credentials or a database.

From this worktree, with the role URLs and existing `RAIL_RUNTIME_IMAGE` supplied
by the owner:

```sh
cd <home>/work/wt/railway-bigdata/eng-refresh
test -f "$HOME/t9/README.md"
export RAIL_EXTERNAL_DRIVE_MARKER="$HOME/t9/README.md"
export RAIL_RAW_ROOT="$HOME/<data-drive>/data/RAILWAY/b-refresh/live/raw"
export RAIL_OUTPUT_ROOT="<home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-refresh/a2-impl/live"
export RAIL_POSTGRES_PORT=55483
export RAIL_WEB_PORT=0
export RAIL_JOB_BACKEND=thin-ledger
mkdir -p "$RAIL_RAW_ROOT" "$RAIL_OUTPUT_ROOT/refresh"
rf() { docker compose --env-file /dev/null -p rail-b-refresh -f compose.yaml -f config/refresh/compose.live.yaml --profile system "$@"; }
git rev-parse HEAD > "$RAIL_OUTPUT_ROOT/refresh/code-revision.txt"
cp contracts/digest.json "$RAIL_OUTPUT_ROOT/refresh/contracts-digest.json"
rf run --rm --no-deps jobs-setup python -m railway_engine refresh configure --workspace system --output /rail/output/refresh/config.json
rf run --rm --no-deps jobs-setup python -m railway_engine refresh setup --config /rail/output/refresh/config.json
rf run --rm --no-deps refresh-timer python -m railway_engine refresh status > "$RAIL_OUTPUT_ROOT/refresh/before.json"
rf up --no-build --pull never -d worker-net worker-cpu reaper refresh-timer
rf exec -T refresh-timer python -m railway_engine refresh health
```

Setup chooses the next future 11:30/23:30 **Europe/Brussels** slot. Let two due
windows complete without `jobs launch`, `refresh setup` or injected clocks.
Allow at least 12 hours between observations; when spanning the spring DST
change, the morning gap is 11 hours, so extend observation to the next slot to
retain the required wall-time denominator. Record actual UTC timestamps.

After the first window is published, collect evidence and restart only the timer:

```sh
rf exec -T refresh-timer python -m railway_engine refresh status > "$RAIL_OUTPUT_ROOT/refresh/first-window.json"
rf stop -t 15 refresh-timer
rf up --no-build --pull never -d refresh-timer
rf exec -T refresh-timer python -m railway_engine refresh health
```

After the second published window, use new CLI processes/connections:

```sh
rf exec -T refresh-timer python -m railway_engine refresh status > "$RAIL_OUTPUT_ROOT/refresh/second-window.json"
rf logs --no-color --timestamps refresh-timer > "$RAIL_OUTPUT_ROOT/refresh/timer.log"
rf logs --no-color --timestamps worker-net worker-cpu reaper > "$RAIL_OUTPUT_ROOT/refresh/workers.log"
```

Expected evidence: two distinct `windows[].id` roots with status `succeeded`,
checkpoint `refresh.due_at` at real scheduled UTC instants, timezone, revision,
missed-window count, and recipe pins. Each window needs three sealed groups,
exact data/TOC/structure fetch IDs and `input_manifest_sha`, with publication
state `published`. `last_successful_capture_at` and
`last_published_capture_at` must advance; `latest_published_at` may stay unchanged
when the same reading is reused. Preserve seven successful capture receipts per
complete window (shared TOC plus data and DSD for each of three datasets).
The status exports retain group IDs and clocks. If freshness remains `never`,
`late`, `failed` or `held`, retain that result; do not call the live proof passed.

Unchanged-byte deduplication, controlled revision, 304 and retry mechanics are
fixture cases in BG/RF, not guaranteed real publisher events. A live revision
must be labeled observed only if one actually occurs. For a restart catch-up
check, leave the timer stopped across a due slot, then restart it; expect only
the latest due window and exact skipped count. Record this separately from the
two on-time unattended windows; do not manufacture timestamps.

Stop scheduling first, then drain the existing roots before stopping workers:

```sh
rf run --rm --no-deps refresh-timer python -m railway_engine refresh pause
rf stop -t 15 refresh-timer
rf run --rm --no-deps refresh-timer python -m railway_engine refresh status > "$RAIL_OUTPUT_ROOT/refresh/stopped.json"
# Once all listed roots are terminal (or explicitly cancelled through Jobs):
rf stop -t 30 worker-net worker-cpu reaper
rf rm -f refresh-timer
```

Pause is durable; it does not cancel in-flight work. A fault exits the timer with
code 2 and a persisted pause. Restore the pinned source/profile/config revision,
inspect existing root failures, and only then run
`rf run --rm --no-deps refresh-timer python -m railway_engine refresh resume`.
Changing recipe deliberately requires a new config revision (`configure
--revision 2` into a new file), with the previous schedule paused and drained.
Never delete captures, rewrite immutable definitions, reorder migrations, or
rewind schedule cursors to retry a failed window. Use Jobs' existing retry CLI.

Keep review-dependent corpus capacity **0**. This procedure supplies no genuine
timed human review measurements and proves no capacity estimate.
