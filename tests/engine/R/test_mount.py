import pytest


def test_missing_mount_no_local_fallback(tmp_path):
    from railway_engine.storage import MountUnavailable, Storage

    root = tmp_path / "would-be-local-fallback"
    with pytest.raises(MountUnavailable):
        Storage(root, None, mount_marker=tmp_path / "unplugged" / "README.md")
    assert not root.exists()
