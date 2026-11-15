# Storage component (R)

`Storage(root, connection)` implements the frozen `put(stream, metadata)`, `open(sha, options)` and `cleanup(options)` ports. Connections may return tuple or dictionary rows. Use autocommit connections; caller-owned publication transactions may wrap writes. Returned artifact metadata uses JSON-safe identifiers and timestamps.

The root must already exist below the configured mounted-drive marker (`<data-drive>/README.md` by default), on the same device. Every operation rechecks the mount. Directory descriptors and `O_NOFOLLOW` protect path traversal. A caller can supply a different marker for a deployment mount or an isolated synthetic test, never an automatic local fallback.

Bytes stream into a temporary file on that drive. The writer fsyncs, verifies SHA-256/size, locks the hash, renames atomically and registers the artifact. Gateway publication registers the fetch in the same transaction, and handler publication shares J's fenced success transaction. A killed transaction can leave a hash-named orphan; bounded reconciliation scans at most 1,000 entries with a one-hour grace period. It hash-checks orphan bytes and removes them only during an applied sweep. Temporary capture streams are unlinked immediately; interrupted `put` staging files remain non-durable staging, never final blobs.

`open` verifies the complete file before returning a stream, then appends access evidence. Missing bytes raise `ArtifactUnavailable(state='unavailable')`. Reading never regenerates a file. `regenerate(sha, stream, actor_context=...)` accepts only registered regenerable files, checks the exact expected hash and appends a restore audit. Canonical provenance is never deleted or updated.

Cleanup defaults to inventory. `--apply` enables deletion; `--force` also requires `--reason`. Only the requested retention class is considered. A citation protects the connected artifact family, including text pointers, source/derivative links, parse output and page-image/OCR references. The cleanup transaction freezes graph inserts and locks the hash. Audits record protected, eligible, removed and failed outcomes. `before` uses the latest access, rechecked under lock. Filesystem and SQL cannot commit atomically: a crash after unlink may leave the register's last observed state stale; reopening still returns unavailable, and an applied retry reconciles it without changing provenance.

P should route the central `storage` command to `railway_engine.storage.cli:main`. Until that dispatcher exists:

```sh
PYTHONPATH=src .venv/bin/python -m railway_engine.storage cleanup --class regenerable --dry-run
```

The CLI uses `RAIL_RAW_ROOT`, `RAIL_DATABASE_URL`, `RAIL_WORKSPACE_ID`, and optional `RAIL_USER_ID`. It never reads credential files. S owns runtime grants: `raw.storage_register`, `raw.storage_lock`, read access to the register, and the trusted storage audit operations are required by the storage service; `raw.storage_cleanup_gate` and cleanup/orphan auditing are administrative capabilities. Do not expose arbitrary audit action/result arguments to users or model-facing SQL roles. `admin.v_storage` belongs to `view_owner`; S grants the admin browser SELECT. Until S lands, acceptance uses the isolated bootstrap test connection, not claimed runtime permissions.

`CellWindows` dispatches verified bytes and bounded row/column windows to A's registered source decoder. R contains no source-specific parsing. Registration is trusted application composition.
