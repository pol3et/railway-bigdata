"""Source-derived administrative identity draft, separate from funding records."""
from uuid import NAMESPACE_URL, UUID, uuid5
from .selection import BLOCKED, PrerequisiteMissing, check, validate_selection


def identity_draft(selection, title):
    """Prepare canonical rows without fabricating publication or audit receipts.

    Stage two verifies title evidence against the registered generation and
    publishes these rows under a separate primary reading in a migrator-only
    transaction. A draft is never a discoverable project or an accepted link.
    """
    validate_selection(selection)
    if (title['source_sha256'] != selection['source_sha256'] or
            title['document_id'] != selection['document_id'] or
            title['strength'] not in ('native_verified', 'text_layer_verified') or
            title['text'].strip() != 'Projekt Koralmbahn'):
        raise ValueError('Verified report title from the selected source required')
    UUID(title['evidence_id'])
    key = 'rechnungshof:project:koralmbahn'
    project = str(uuid5(NAMESPACE_URL, key))
    records = [dict(id=project, kind='entity', lineage_key=key,
        evidence_id=title['evidence_id'], data=dict(entity_type='project',
        origin_source_id=selection['source_id'], native_namespace='rechnungshof:project', native_key='koralmbahn')),
        dict(id=str(uuid5(NAMESPACE_URL, key+':name')), kind='entity_name', lineage_key=key+':name',
        evidence_id=title['evidence_id'], data=dict(entity_id=project, name='Koralmbahn', name_kind='source_label', language='de'))]
    return dict(schema_version=1, status='prepared_unpublished', project_id=project,
                edition_id=selection['edition_id'], processor_key='project.real_identity@1',
                parent_input_manifest_sha=selection['input_manifest_sha'],
                rows=dict(records=records))


def publish_identity(selection, *, connection, storage, actor_id, workspace_id, cancel, deadline):
    check(cancel, deadline)
    # Never silently fall back to the old unregistered canonical writer.
    raise PrerequisiteMissing(BLOCKED)
