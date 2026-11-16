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


def test_publication_stops_at_stage_boundary(selection):
    from railway_engine.project_real.identity import publish_identity
    from railway_engine.project_real.selection import PrerequisiteMissing
    with pytest.raises(PrerequisiteMissing, match='evpub'):
        publish_identity(selection, connection=None, storage=None, actor_id=None,
                         workspace_id=None, cancel=None, deadline=time.monotonic()+10)
