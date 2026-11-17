from concurrent.futures import ThreadPoolExecutor
import time
import pytest


def test_identity_is_source_backed_and_deterministic(selection):
    from railway_engine.project_real.identity import identity_draft
    title = dict(evidence_id=selection['evidence_id'], text='Projekt Koralmbahn',
                 source_sha256=selection['source_sha256'], document_id=selection['document_id'],
                 strength='native_verified')
    with ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(lambda _: identity_draft(selection, title), range(2)))
    assert values[0] == values[1]
    draft = values[0]
    entity, name = draft['rows']['records']
    assert entity['data']['entity_type'] == 'project'
    assert entity['data']['origin_source_id'] == selection['source_id']
    assert name['data']['name_kind'] == 'source_label'
    assert name['data']['name'] == 'Koralmbahn'
    assert draft['status'] == 'prepared_unpublished'
    assert 'admin_action_id' not in draft


@pytest.mark.parametrize('change', ['wrong_project', 'wrong_source', 'unverified', 'foreign_document'])
def test_identity_needs_verified_title(selection, change):
    from railway_engine.project_real.identity import identity_draft
    title = dict(evidence_id=selection['evidence_id'], text='Projekt Koralmbahn',
                 source_sha256=selection['source_sha256'], document_id=selection['document_id'],
                 strength='native_verified')
    if change == 'wrong_project': title['text'] = 'Another project'
    if change == 'wrong_source': title['source_sha256'] = 'f'*64
    if change == 'unverified': title['strength'] = 'generated'
    if change == 'foreign_document': title['document_id'] = selection['passage_id']
    with pytest.raises(ValueError): identity_draft(selection, title)


def test_publication_requires_explicit_context(selection):
    from railway_engine.project_real.identity import publish_identity
    from railway_engine.project_real.selection import PrerequisiteMissing
    with pytest.raises(PrerequisiteMissing):
        publish_identity(selection, connection=None, storage=None, actor_id=None,
                         workspace_id=None, cancel=None, deadline=time.monotonic()+10)


def test_audited_identity_publication_is_idempotent(db, published_pdf):
    from railway_engine.project_real.identity import publish_identity
    f = published_pdf
    kw = dict(connection=db, storage=f['storage'], actor_id=f['owner'], workspace_id=f['workspace'],
              cancel=None, deadline=time.monotonic()+30)
    first = publish_identity(f['selection'], **kw)
    assert publish_identity(f['selection'], **kw) == first
    assert first['admin_action_id']
    assert db.execute('SELECT entity_type FROM entity.entity WHERE id=%s', (first['project_id'],)).fetchone()[0] == 'project'
    assert db.execute('SELECT input_manifest_sha FROM core.reading WHERE id=%s', (first['reading_id'],)).fetchone()[0] == first['input_manifest_sha']
    assert db.execute('SELECT count(*) FROM review.decision').fetchone()[0] == 0
    assert f['selection']['page_status'] == 'needs_review'
    assert f['selection']['page_escalations'] == ['quote_not_unique_or_mismatched']


def test_identity_publication_requires_migrator_and_current_source(db, published_pdf):
    from railway_engine.project_real.identity import publish_identity
    import psycopg
    f = published_pdf
    kw = dict(connection=db, storage=f['storage'], actor_id=f['owner'], workspace_id=f['workspace'], cancel=None, deadline=time.monotonic()+30)
    with db.transaction():
        db.execute('SET LOCAL ROLE app_rw')
        with pytest.raises(PermissionError), db.transaction():
            publish_identity(f['selection'], **kw)
    with pytest.raises(ValueError):
        publish_identity(f['selection'] | {'passages_sha':'f'*64}, **kw)


def test_concurrent_identity_publication_has_one_audited_effect(db, published_pdf):
    import psycopg
    from railway_engine.storage import Storage
    from railway_engine.project_real.identity import publish_identity
    f = published_pdf
    def publish(_):
        with psycopg.connect(db.info.dsn, autocommit=True) as other:
            return publish_identity(f['selection'], connection=other, storage=Storage(f['storage'].root, other),
                actor_id=f['owner'], workspace_id=f['workspace'], cancel=None, deadline=time.monotonic()+30)
    with ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(publish, range(2)))
    assert values[0] == values[1]
    assert db.execute("SELECT count(*) FROM ops.admin_action WHERE action='project.real_identity'").fetchone()[0] == 1
