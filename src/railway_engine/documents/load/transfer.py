"""Same-volume, no-clobber promotion; retry never destroys the only valid bytes."""
import os
import stat
import time

from railway_engine.storage import Storage
from railway_engine.storage.store import IntegrityError


def check(cancel=None, deadline=None):
    if (cancel is not None and cancel.is_set()) or (deadline is not None and time.monotonic() >= deadline):
        raise TimeoutError('Document intake stopped')


def promote(source_root, raw_root, sha, byte_count, *, mount_marker, cancel=None, deadline=None):
    """Add a verified hard link, retaining the source for interrupted-import retries.

    No duplicate payload is copied. Registry publication is a separate evpub step.
    Both roots must reside on the same mounted drive. A conflicting destination
    is never replaced, even when two imports race.
    """
    check(cancel, deadline)
    if type(byte_count) is not int or byte_count <= 0:
        raise ValueError('A nonempty capture and its exact size are required')
    source = Storage(source_root, None, mount_marker=mount_marker)
    target = Storage(raw_root, None, mount_marker=mount_marker)
    key = Storage.key(sha)
    if source.device != target.device:
        raise IntegrityError('Promotion requires the same volume')
    parts = key.split('/')[:-1]
    with source._directory(parts) as src:
        with os.fdopen(os.open(sha, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=src), 'rb') as stream:
            Storage._verify(stream, sha, byte_count)
            original = os.fstat(stream.fileno())
            check(cancel, deadline)
            with target._directory(parts, create=True) as dst:
                check(cancel, deadline)
                try:
                    os.link(sha, sha, src_dir_fd=src, dst_dir_fd=dst, follow_symlinks=False)
                except FileExistsError:
                    pass
                with os.fdopen(os.open(sha, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dst), 'rb') as saved:
                    Storage._verify(saved, sha, byte_count)
                    current = os.stat(sha, dir_fd=src, follow_symlinks=False)
                    if not stat.S_ISREG(current.st_mode) or (original.st_dev, original.st_ino) != (current.st_dev, current.st_ino):
                        raise IntegrityError('Capture changed during promotion')
                os.fsync(dst)
    return target.root / key
