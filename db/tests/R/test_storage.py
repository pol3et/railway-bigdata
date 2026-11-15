import hashlib
import io
from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb


def cite(db, sha, text_sha=None):
    return db.execute("""INSERT INTO raw.evidence(artifact_sha,text_artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
        VALUES (%s,%s,'text_span','{}',%s,'original_bytes','excerpt','native_verified') RETURNING id""",
        (sha, text_sha, uuid4().hex*2)).fetchone()[0]


def test_every_stored_file_registered(store, db, metadata):
    a = store.put(io.BytesIO(b'first'), metadata)
    b = store.put(io.BytesIO(b'second'), dict(metadata, source_artifact_sha=a['sha256']))
    assert a['sha256'] == hashlib.sha256(b'first').hexdigest()
    files = {p.name for p in store.root.glob('sha256/*/*/*')}
    rows = db.execute('SELECT sha256,source_id,retention_class FROM raw.artifact').fetchall()
    assert files <= {r[0] for r in rows}
    assert all(str(r[1]) == metadata['source_id'] and r[2] == 'regenerable' for r in rows if r[0] in files)
    assert db.execute('SELECT source_artifact_sha FROM raw.artifact WHERE sha256=%s', (b['sha256'],)).fetchone()[0] == a['sha256']


def test_cleanup_by_class_refuses_cited(store, db, metadata, actor):
    original = store.put(io.BytesIO(b'original-'+uuid4().bytes), dict(metadata, durability='original', retention_class='original'))
    derivative = store.put(io.BytesIO(b'derived-'+uuid4().bytes), dict(metadata, source_artifact_sha=original['sha256']))
    spare = store.put(io.BytesIO(b'spare-'+uuid4().bytes), metadata)
    cite(db, original['sha256'])
    options = dict(retention_class='regenerable', actor_context=actor)
    dry = store.cleanup(options)
    assert derivative['sha256'] in dry['protected']
    assert spare['sha256'] in dry['eligible']
    assert dry['removed'] == []
    actual = store.cleanup(dict(options, dry_run=False))
    assert spare['sha256'] in actual['removed']
    assert (store.root / derivative['storage_key']).exists()
    assert (store.root / original['storage_key']).exists()


def test_forced_cleanup_audited(store, db, metadata, actor):
    from railway_engine.storage import ArtifactUnavailable
    a = store.put(io.BytesIO(uuid4().bytes), metadata)
    cite(db, a['sha256'])
    opts = dict(retention_class='regenerable', dry_run=False, force=True, actor_context=actor)
    with pytest.raises(ValueError, match='reason'):
        store.cleanup(opts)
    result = store.cleanup(dict(opts, reason='Synthetic deletion test'))
    assert a['sha256'] in result['removed']
    row = db.execute("SELECT params,result,reason FROM ops.admin_action WHERE target_id=%s AND action='storage.cleanup' ORDER BY at DESC LIMIT 1", (a['sha256'],)).fetchone()
    assert row[0]['force'] is True and row[1]['state'] == 'removed'
    assert row[2] == 'Synthetic deletion test'
    assert db.execute('SELECT count(*) FROM raw.evidence WHERE artifact_sha=%s', (a['sha256'],)).fetchone()[0] == 1
    with pytest.raises(ArtifactUnavailable):
        store.open(a['sha256'], dict(purpose='viewer', actor_context=actor))
    assert db.execute('SELECT state FROM admin.v_storage WHERE sha256=%s', (a['sha256'],)).fetchone()[0] == 'removed'


def test_access_updates_derived_last_use_without_mutation(store, db, metadata, actor):
    a = store.put(io.BytesIO(uuid4().bytes), metadata)
    before = db.execute('SELECT stored_at FROM raw.artifact WHERE sha256=%s', (a['sha256'],)).fetchone()[0]
    with store.open(a['sha256'], dict(purpose='viewer', actor_context=actor)) as f:
        assert hashlib.sha256(f.read()).hexdigest() == a['sha256']
    stored, last = db.execute('SELECT stored_at,last_use FROM admin.v_storage WHERE sha256=%s', (a['sha256'],)).fetchone()
    assert stored == before and last >= stored
    with pytest.raises(Exception, match='append-only'):
        db.execute('UPDATE raw.artifact SET stored_at=now() WHERE sha256=%s', (a['sha256'],))


def test_killed_download_no_final_blob(store, db, metadata):
    class Killed:
        def read(self, size):
            raise KeyboardInterrupt('killed before publish')
    with pytest.raises(KeyboardInterrupt):
        store.put(Killed(), metadata)
    assert not list(store.root.glob('sha256/*/*/*'))
    assert not list((store.root / 'tmp').iterdir())


def test_failed_registration_has_bounded_orphan_recovery(store, db, metadata, actor):
    with pytest.raises(Exception):
        store.put(io.BytesIO(b'orphan test bytes'), dict(metadata, source_id=str(uuid4())))
    sha = hashlib.sha256(b'orphan test bytes').hexdigest()
    orphan = store.root / f'sha256/{sha[:2]}/{sha[2:4]}/{sha}'
    # Ordinary registration failure cleans its own unregistered file.
    assert not orphan.exists()
    orphan.parent.mkdir(parents=True, exist_ok=True)
    orphan.write_bytes(b'orphan test bytes')  # simulate SIGKILL after atomic rename
    result = store.reconcile_orphans(actor_context=actor, dry_run=True, grace_seconds=0)
    assert sha in result['eligible'] and orphan.exists()
    result = store.reconcile_orphans(actor_context=actor, dry_run=False, grace_seconds=0)
    assert sha in result['removed'] and not orphan.exists()


def test_open_refuses_hash_corruption_and_path_escape(store, metadata, actor, tmp_path):
    from railway_engine.storage import IntegrityError
    a = store.put(io.BytesIO(b'checked bytes'), metadata)
    path = store.root / a['storage_key']
    path.write_bytes(b'wrong bytes')
    with pytest.raises(IntegrityError):
        store.open(a['sha256'], dict(purpose='viewer', actor_context=actor))
    path.unlink()
    outside = tmp_path / 'outside'
    outside.write_bytes(b'checked bytes')
    path.symlink_to(outside)
    with pytest.raises((IntegrityError, OSError)):
        store.open(a['sha256'], dict(purpose='viewer', actor_context=actor))
