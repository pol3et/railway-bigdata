"""Exercise merged G/R public ports under the deployed S capabilities."""
from io import BytesIO
import pytest
import psycopg
from psycopg.types.json import Jsonb
from railway_engine.storage import Storage


def test_gateway_budget_port_has_real_grant(db):
    workspace = db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]
    db.execute('SET LOCAL ROLE job_runner')
    room = db.execute("SELECT ops.model_room_left(%s,'judge','hosted')", (workspace,)).fetchone()[0]
    assert room['money_left'] == 5000000 and room['state'] == 'normal'
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("SELECT ops.reserve_model_call('{}'::jsonb)")


def test_storage_put_open_and_cleanup_use_real_grants(db, tmp_path):
    source = db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0]
    workspace = db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]
    (tmp_path / 'README.md').touch()
    raw = tmp_path / 'raw'
    raw.mkdir()
    store = Storage(raw, db, mount_marker=tmp_path / 'README.md')
    db.execute('SET LOCAL ROLE doc_writer')
    artifact = store.put(BytesIO(b'synthetic permission check'), dict(source_id=str(source),
        artifact_class='page_image', durability='regenerable', retention_class='regenerable',
        run_id=None, media_type='text/plain'))
    actor = {'workspace_id':str(workspace),'user_id':None}
    with store.open(artifact['sha256'], dict(purpose='permission check',actor_context=actor)) as stream:
        assert stream.read() == b'synthetic permission check'
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute('DELETE FROM raw.artifact')
    db.execute('SET LOCAL ROLE admin_ops')
    inventory = store.cleanup(dict(retention_class='regenerable', dry_run=True, force=False, actor_context=actor))
    assert inventory['eligible'] == [artifact['sha256']]
    assert not inventory['removed'] and not inventory['failures']


def test_document_attribution_reads_only_required_job_columns(db):
    db.execute('SET LOCAL ROLE doc_writer')
    db.execute('SELECT id,workspace_id FROM ops.run LIMIT 0')
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute('SELECT payload FROM ops.run LIMIT 0')
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute('UPDATE ops.run SET status=status')


def test_job_runner_has_no_raw_evidence_write_capability(db):
    db.execute('SET LOCAL ROLE job_runner')
    for statement in ("SELECT raw.storage_register('{}'::jsonb)",
                      "SELECT raw.storage_write_lock(repeat('a',64))",
                      'INSERT INTO raw.artifact(sha256) VALUES (repeat(\'a\',64))'):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute(statement)
