"""Source-derived administrative identity draft, separate from funding records."""
import time
from uuid import NAMESPACE_URL, UUID, uuid5, uuid4
from psycopg.types.json import Jsonb
from .selection import PrerequisiteMissing, check, validate_selection, published_passages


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
    if connection is None or storage is None or not actor_id or not workspace_id:
        raise PrerequisiteMissing('Explicit migrator, storage, issuer and workspace required')
    validate_selection(selection)
    from railway_engine.db.time import CanonicalWriter
    from railway_engine.documents.publication.lineage import input_manifest, input_entry, config_digest
    from railway_engine.storage.manifests import ManifestStore
    from railway_engine.review import digest
    db = connection
    with db.transaction():
        if not db.execute("SELECT pg_has_role(current_user,'data_owner','MEMBER')").fetchone()[0]:
            raise PermissionError('Identity publication requires the migrator')
        # Runtime users cannot assume data_owner. This is a synchronous admin import.
        db.execute('SET LOCAL ROLE data_owner')
        for setting in ('statement_timeout', 'lock_timeout'):
            db.execute('SELECT set_config(%s,%s,true)', (setting, str(max(1, int((deadline-time.monotonic())*1000)))))
        db.execute("SELECT review.actor(%s,'admin')", (actor_id,))
        if not db.execute('SELECT id FROM app.workspace WHERE id=%s', (workspace_id,)).fetchone():
            raise ValueError('Existing workspace required')
        db.execute('SELECT review.assignee_role(%s)', (selection['assignee'],))
        item = dict(document_id=selection['document_id'], edition_id=selection['edition_id'], sha256=selection['source_sha256'])
        rows = published_passages(db, item, page=selection['pdf_page'])
        selected = [r for r in rows if r['passage_id'] == selection['passage_id']]
        if len(selected) != 1 or any(selected[0][k] != selection[k] for k in
                ('passages_sha', 'input_manifest_sha', 'source_id', 'reading_id', 'evidence_id')):
            raise ValueError('Identity requires the current selected source')
        titles = [r for r in published_passages(db, item, page=1)
                  if r['text'].strip() == 'Projekt Koralmbahn'
                  and r['strength'] in ('native_verified', 'text_layer_verified')
                  and r['retention'] == 'original_bytes' and r['page_status'] in ('accepted', 'needs_review')]
        if len(titles) != 1:
            raise ValueError('One verified retained report title required on the cover')
        title = titles[0]
        draft = identity_draft(selection, title)
        with storage.open(selection['source_sha256'], dict(purpose='project_real_identity',
                         actor_context={'workspace_id': workspace_id, 'user_id': actor_id})):
            pass
        db.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('project-real-identity:koralmbahn',))
        registration = dict(owner_role='acq_writer', lane='cpu', queue_key='project-real-admin', priority_class='admin',
            max_attempts=1, backoff={}, timeout_s=60, heartbeat_s=10, idempotency_template='identity-input',
            payload_schema={}, result_schema={}, cost_class='none', concurrency_cap=1, network='none',
            event_fields={}, handler='railway_engine.project_real.identity:publish_identity', test_ref='tests/engine/PR')
        keys = list(registration)
        from psycopg import sql
        db.execute(sql.SQL('INSERT INTO ops.processor(processor_key,{}) VALUES (%s,{}) ON CONFLICT DO NOTHING').format(
            sql.SQL(',').join(map(sql.Identifier, keys)), sql.SQL(',').join(sql.Placeholder() for _ in keys)),
            ['project.real_identity@1', *[Jsonb(v) if isinstance(v, dict) else v for v in registration.values()]])
        actual = db.execute(sql.SQL('SELECT {} FROM ops.processor WHERE processor_key=%s').format(
            sql.SQL(',').join(map(sql.Identifier, keys))), ('project.real_identity@1',)).fetchone()
        if dict(zip(keys, actual)) != registration:
            raise ValueError('Conflicting identity processor registration')
        body = input_manifest([input_entry(selection['source_sha256'], 'data', 'sha256:'+selection['source_sha256'])],
            processor_key='project.real_identity@1', processor_version='1', code_path=__file__,
            settings=dict(project='Koralmbahn', title_evidence_id=title['evidence_id']), pages=[1], models=[],
            parents=sorted({selection['input_manifest_sha'], title['input_manifest_sha']}))
        pin = ManifestStore(db, storage).put('input_manifest', body, source_id=selection['source_id'], run_id=None)
        prior = db.execute("SELECT result FROM ops.admin_action WHERE action='project.real_identity' AND target_id=%s", (draft['project_id'],)).fetchall()
        if prior:
            if len(prior) != 1 or prior[0][0]['input_manifest_sha'] != pin:
                raise ValueError('Conflicting published project identity')
            return prior[0][0]
        conflicts = db.execute("""SELECT e.id FROM entity.entity e LEFT JOIN entity.entity_name n ON n.entity_id=e.id
            WHERE e.id=%s OR (e.entity_type='project' AND n.normalised_name='koralmbahn')""", (draft['project_id'],)).fetchall()
        if conflicts:
            raise ValueError('Existing project identity requires reconciliation')
        writer = CanonicalWriter(db)
        reading = str(writer.start_reading(selection['edition_id'], 'project.real_identity@1', '1', config_digest(digest(draft), pin)))
        writer.publish_reading(reading, draft['rows'] | {'input_manifest_sha': pin})
        action = str(uuid4())
        receipt = dict(schema_version=1, project_id=draft['project_id'], reading_id=reading,
                       input_manifest_sha=pin, admin_action_id=action, title_evidence_id=title['evidence_id'],
                       actor_id=actor_id, workspace_id=workspace_id, assignee=selection['assignee'])
        db.execute("""INSERT INTO ops.admin_action(id,workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
            VALUES(%s,%s,%s,'project.real_identity','project',%s,%s,%s,%s)""",
            (action, workspace_id, actor_id, draft['project_id'], uuid4(), Jsonb(dict(selection=selection)), Jsonb(receipt)))
        check(cancel, deadline)
        return receipt
