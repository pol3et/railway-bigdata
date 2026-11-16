# Eurostat refresh configuration

Generate a workspace-bound JSON definition with `python -m railway_engine refresh
configure --workspace system --output /absolute/path/config.json`. This reads
workspace/source registration and starts no work. It refuses to overwrite a file.
`configure` and `setup` use `RAIL_MIGRATOR_DATABASE_URL`; `run`, `health`, `pause`
and `resume` use `RAIL_JOB_DATABASE_URL`; `status` uses
`RAIL_ADMIN_RO_DATABASE_URL`. Environment values are never logged.

The generated closed `rail-refresh/1` configuration requires all ten fields:
`schema_version`, `workspace_id`, `source_id`, `flow_key`, `job_key`,
`config_revision`, `timezone`, `local_times`, `catch_up`, `freshness_s`.
The job key is `<workspace UUID>:eurostat:<revision>`. The flow is `stats_refresh`,
cadence is `["11:30", "23:30"]` in `Europe/Brussels`, catch-up is `latest`, and
freshness is 86400 seconds. The file is bounded to 32 KiB. There is no cron parser.

`setup --config PATH` installs the next strictly future slot. Repeated setup
preserves cursors. `run --config PATH` polls database time every 30 seconds in the
foreground, using a one-second lock timeout and five-second statement timeout.
SIGINT/SIGTERM ends the loop; there is no automatic activation.

`compose.live.yaml` is an explicitly selected overlay, relative to the repository's
base `compose.yaml`. It does not affect ordinary startup. See
[`live-proof.md`](../../src/railway_engine/refresh/live-proof.md) for the separate
two-window proof and shutdown commands.
