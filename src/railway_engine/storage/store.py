import hashlib
import os
import re
import stat
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from psycopg import Error as DatabaseError
from railway_engine.data_root import default_marker
from psycopg.rows import dict_row, tuple_row
from psycopg.types.json import Jsonb


class MountUnavailable(RuntimeError):
    pass


class IntegrityError(RuntimeError):
    pass


class ArtifactUnavailable(FileNotFoundError):
    state = "unavailable"


class Storage:
    def __init__(self, root, connection, *, mount_marker=None):
        self.root = Path(root).absolute()
        self.marker = Path(mount_marker or os.environ.get("RAIL_EXTERNAL_DRIVE_MARKER") or default_marker()).expanduser()
        self.db = connection
        self._check_mount()
        self.device = self.root.stat().st_dev
        self.root = self.root.resolve(strict=True)

    def _check_mount(self):
        try:
            marker = self.marker.resolve(strict=True)
            root = self.root.resolve(strict=True)
            if not marker.is_file() or not root.is_relative_to(marker.parent):
                raise MountUnavailable(
                    "Raw root must be on the configured mounted drive"
                )
            if root.stat().st_dev != marker.stat().st_dev or (
                hasattr(self, "device") and root.stat().st_dev != self.device
            ):
                raise MountUnavailable("Raw drive changed or is unavailable")
        except OSError as e:
            raise MountUnavailable(
                "Raw drive marker or root is unavailable; no fallback"
            ) from e

    @staticmethod
    def key(sha):
        if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha):
            raise ValueError("Invalid artifact hash")
        return f"sha256/{sha[:2]}/{sha[2:4]}/{sha}"

    @contextmanager
    def _directory(self, parts=(), *, create=False):
        self._check_mount()
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in parts:
                if part in (".", "..") or "/" in part:
                    raise IntegrityError("Unsafe path component")
                if create:
                    try:
                        os.mkdir(part, mode=0o700, dir_fd=fd)
                        os.fsync(fd)
                    except FileExistsError:
                        pass
                child = os.open(
                    part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
                )
                os.close(fd)
                fd = child
            yield fd
        finally:
            os.close(fd)

    @contextmanager
    def temporary_file(self):
        """Anonymous staging bytes stay on the required drive, even on SIGKILL."""
        with self._directory(("tmp",), create=True) as parent:
            name = "stage-" + uuid4().hex
            fd = os.open(
                name,
                os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW,
                0o600,
                dir_fd=parent,
            )
            os.unlink(name, dir_fd=parent)
        with os.fdopen(fd, "w+b") as stream:
            yield stream

    @staticmethod
    def _verify(f, sha, count=None):
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise IntegrityError("Artifact is not a regular file")
        digest = hashlib.file_digest(f, "sha256").hexdigest()
        if digest != sha or (count is not None and f.tell() != count):
            raise IntegrityError("Stored size or SHA-256 differs from register")
        f.seek(0)

    def scalar(self, query, params=()):
        with self.db.cursor(row_factory=tuple_row) as cur:
            return cur.execute(query, params).fetchone()[0]

    def _row(self, sha):
        with self.db.cursor(row_factory=dict_row) as cur:
            return cur.execute(
                "SELECT * FROM raw.artifact WHERE sha256=%s", (sha,)
            ).fetchone()

    def _audit(self, sha, action, actor, params, result, reason=None):
        self.db.execute(
            "SELECT raw.storage_audit(%s,%s,%s,%s,%s,%s)",
            (sha, action, Jsonb(actor), Jsonb(params), Jsonb(result), reason),
        )

    @staticmethod
    def _public(row):
        keys = (
            "sha256",
            "storage_key",
            "byte_count",
            "media_type",
            "artifact_class",
            "source_id",
            "durability",
            "retention_class",
            "stored_at",
        )
        return {
            k: str(row[k])
            if k == "source_id"
            else row[k].isoformat()
            if isinstance(row[k], datetime)
            else row[k]
            for k in keys
        }

    def put(self, stream, metadata):
        return self._put(stream, metadata)

    def _put(
        self,
        stream,
        metadata,
        register_fetch=None,
        *,
        expected_sha=None,
        restoring=False,
    ):
        """Internal hook keeps a capture and its fetch in one database transaction."""
        temp = str(uuid4())
        published = False
        registered = False
        sha = None
        with self._directory(("tmp",), create=True) as tmpfd:
            try:
                fd = os.open(
                    temp,
                    os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=tmpfd,
                )
                with os.fdopen(fd, "w+b") as out:
                    digest, count = hashlib.sha256(), 0
                    while chunk := stream.read(65536):
                        count += len(chunk)
                        digest.update(chunk)
                        out.write(chunk)
                    out.flush()
                    os.fsync(out.fileno())
                    sha = digest.hexdigest()
                    if expected_sha is not None and sha != expected_sha:
                        raise IntegrityError("Regeneration produced a different hash")
                    out.seek(0)
                    self._verify(out, sha, count)
                key = self.key(sha)
                with self.db.transaction():
                    self.db.execute("SELECT raw.storage_write_lock(%s)", (sha,))
                    registered = self._row(sha) is not None
                    with self._directory(key.split("/")[:-1], create=True) as dest:
                        try:
                            existing = os.open(
                                sha,
                                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                dir_fd=dest,
                            )
                        except FileNotFoundError:
                            if registered and not restoring:
                                raise ArtifactUnavailable(
                                    "Registered bytes are missing; use explicit regeneration"
                                )
                            os.rename(temp, sha, src_dir_fd=tmpfd, dst_dir_fd=dest)
                            os.fsync(dest)
                            os.fsync(tmpfd)
                            published = True
                        else:
                            with os.fdopen(existing, "rb") as f:
                                self._verify(f, sha, count)
                        value = dict(
                            metadata, sha256=sha, storage_key=key, byte_count=count
                        )
                        self.db.execute(
                            "SELECT raw.storage_register(%s)", (Jsonb(value),)
                        )
                        if register_fetch:
                            register_fetch(sha, count, registered)
                        row = self._row(sha)
                return self._public(row)
            except BaseException:
                if published and not registered:
                    # A hard kill leaves the same bounded orphan for the janitor.
                    with self._directory(self.key(sha).split("/")[:-1]) as dest:
                        os.unlink(sha, dir_fd=dest)
                        os.fsync(dest)
                raise
            finally:
                try:
                    os.unlink(temp, dir_fd=tmpfd)
                except FileNotFoundError:
                    pass

    def verify_integrity(self, sha256):
        """Validate publication inputs without impersonating a user access.

        The publication transaction holds the graph lock until commit. This
        check returns no bytes and therefore creates no user access event.
        """
        key = self.key(sha256)
        self.db.execute("SELECT raw.storage_lock(%s)", (sha256,))
        row = self._row(sha256)
        if row is None:
            raise ArtifactUnavailable("Unregistered artifact")
        with self._directory(key.split("/")[:-1]) as parent:
            fd = os.open(
                sha256, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
            )
        with os.fdopen(fd, "rb") as stream:
            self._verify(stream, sha256, row["byte_count"])

    def open(self, sha256, options):
        key = self.key(sha256)
        with self.db.transaction():
            self.db.execute("SELECT raw.storage_lock(%s)", (sha256,))
            row = self._row(sha256)
            if row is None:
                raise ArtifactUnavailable("Unregistered artifact")
            try:
                with self._directory(key.split("/")[:-1]) as parent:
                    fd = os.open(
                        sha256,
                        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                        dir_fd=parent,
                    )
            except FileNotFoundError as e:
                raise ArtifactUnavailable(
                    "Stored evidence is unavailable; regeneration is separate"
                ) from e
            f = os.fdopen(fd, "rb")
            try:
                self._verify(f, sha256, row["byte_count"])
                self._audit(
                    sha256,
                    "storage.access",
                    options["actor_context"],
                    {k: options[k] for k in ("purpose", "evidence_id") if k in options},
                    {"state": "present"},
                )
            except BaseException:
                f.close()
                raise
        return f

    def regenerate(self, sha256, stream, *, actor_context):
        self.key(sha256)
        row = self._row(sha256)
        if row is None or row["retention_class"] != "regenerable":
            raise ValueError("Only registered regenerable files can be regenerated")
        metadata = {
            k: row[k]
            for k in (
                "artifact_class",
                "durability",
                "retention_class",
                "media_type",
                "source_artifact_sha",
            )
        }
        metadata.update(source_id=str(row["source_id"]), run_id=None)
        with self.db.transaction():
            result = self._put(stream, metadata, expected_sha=sha256, restoring=True)
            self._audit(
                sha256, "storage.restore", actor_context, {}, {"state": "present"}
            )
        return result

    def cleanup(self, options):
        retention = options["retention_class"]
        if retention not in ("original", "unique_derived", "regenerable"):
            raise ValueError("Unknown retention class")
        dry_run, force = options.get("dry_run", True), options.get("force", False)
        if force and not str(options.get("reason") or "").strip():
            raise ValueError("Forced cleanup requires a reason")
        self._check_mount()
        actor = options["actor_context"]
        orphans = self.reconcile_orphans(actor_context=actor, dry_run=dry_run)
        result = {
            "eligible": [],
            "protected": [],
            "removed": [],
            "failures": orphans["failures"],
        }
        with self.db.cursor(row_factory=dict_row) as cur:
            rows = cur.execute(
                "SELECT * FROM admin.v_storage WHERE retention_class=%s AND state='present' AND (%s::timestamptz IS NULL OR last_use<%s::timestamptz)",
                (retention, options.get("before"), options.get("before")),
            ).fetchall()
        for row in rows:
            sha = row["sha256"]
            try:
                with self.db.transaction():
                    cited = self.scalar("SELECT raw.storage_cleanup_gate(%s)", (sha,))
                    if options.get("before") and not self.scalar(
                        "SELECT last_use<%s::timestamptz FROM admin.v_storage WHERE sha256=%s",
                        (options["before"], sha),
                    ):
                        continue
                    required = self.scalar("SELECT raw.storage_required(%s)", (sha,))
                    if required or (cited and not force):
                        result["protected"].append(sha)
                        state = "protected"
                    else:
                        result["eligible"].append(sha)
                        state = "eligible"
                        if not dry_run:
                            with self._directory(
                                self.key(sha).split("/")[:-1]
                            ) as parent:
                                try:
                                    os.unlink(sha, dir_fd=parent)
                                except FileNotFoundError:
                                    pass
                                os.fsync(parent)
                            result["removed"].append(sha)
                            state = "removed"
                    self._audit(
                        sha,
                        "storage.cleanup",
                        actor,
                        {
                            "dry_run": dry_run,
                            "force": force,
                            "retention_class": retention,
                        },
                        {"state": state, "cited": cited},
                        options.get("reason"),
                    )
            except (OSError, IntegrityError, DatabaseError, ValueError) as e:
                failure = {"sha256": sha, "error": type(e).__name__}
                try:
                    with self.db.transaction():
                        self._audit(
                            sha,
                            "storage.cleanup",
                            actor,
                            {"dry_run": dry_run, "force": force},
                            {"state": "failed", "error": type(e).__name__},
                            options.get("reason"),
                        )
                except DatabaseError as audit_error:
                    failure["audit_error"] = type(audit_error).__name__
                result["failures"].append(failure)
        return result

    def reconcile_orphans(
        self, *, actor_context, dry_run=True, limit=1000, grace_seconds=3600
    ):
        self._check_mount()
        result = {"eligible": [], "protected": [], "removed": [], "failures": []}
        for i, path in enumerate(self.root.glob("sha256/*/*/*")):
            if i >= limit:
                break
            if path.is_symlink() or not re.fullmatch("[0-9a-f]{64}", path.name):
                continue
            sha = path.name
            if (
                path.relative_to(self.root).as_posix() != self.key(sha)
                or time.time() - path.stat().st_mtime < grace_seconds
            ):
                continue
            try:
                with self.db.transaction():
                    self.db.execute("SELECT raw.storage_lock(%s)", (sha,))
                    if self._row(sha) is not None:
                        continue
                    with self._directory(self.key(sha).split("/")[:-1]) as parent:
                        with os.fdopen(
                            os.open(sha, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent),
                            "rb",
                        ) as f:
                            self._verify(f, sha)
                        result["eligible"].append(sha)
                        if not dry_run:
                            os.unlink(sha, dir_fd=parent)
                            os.fsync(parent)
                            result["removed"].append(sha)
                    self._audit(
                        sha,
                        "storage.orphan",
                        actor_context,
                        {"dry_run": dry_run},
                        {"state": "eligible" if dry_run else "removed"},
                    )
            except (OSError, IntegrityError, DatabaseError, ValueError) as e:
                result["failures"].append({"sha256": sha, "error": type(e).__name__})
        return result
