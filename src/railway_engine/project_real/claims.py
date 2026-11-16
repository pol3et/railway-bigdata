"""One-passage submission through N and J; J owns durable duplicate detection."""
import time
from psycopg.types.json import Jsonb
from railway_engine.review import digest
from railway_engine.documents.news.service import claim_payload, load_inputs
from .selection import check, validate_selection


def submit_once(jobs, payload, *, context, cancel, deadline):
    """Recover terminal work too: only an audited operator may retry it."""
    with jobs.connection() as db, db.transaction():
        check(cancel, deadline)
        timeout = str(max(1, int((deadline-time.monotonic())*1000)))+'ms'
        db.execute("SELECT set_config('statement_timeout',%s,true),set_config('lock_timeout',%s,true)", (timeout, timeout))
        key = digest(dict(payload=payload, workspace=str(context.workspace_id), conversation=str(context.conversation_id)))
        db.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('project-real:'+key,))
        previous = db.execute('''SELECT id FROM ops.run WHERE processor_key='doc.claim_extract@1'
            AND workspace_id=%s AND conversation_id IS NOT DISTINCT FROM %s AND payload=%s
            ORDER BY queued_at DESC,id DESC LIMIT 1''',
            (context.workspace_id, context.conversation_id, Jsonb(payload))).fetchone()
        queued = {'run_id':previous['id']} if previous else jobs.submit(
            'doc.claim_extract@1', payload, 'scheduled', context=context, connection=db)
        check(cancel, deadline)
    return queued


def extract(selection, *, jobs, reader, storage, context, model, prompt_version, cancel, deadline):
    check(cancel, deadline)
    validate_selection(selection)
    payload = claim_payload(reader, storage, selection['reading_id'], [selection['passage_id']],
        model=model, prompt_version=prompt_version,
        actor_context={'workspace_id': str(context.workspace_id),
                       'user_id': str(context.user_id) if context.user_id else None})
    inputs = load_inputs(reader, storage, payload, actor_context={
        'workspace_id': str(context.workspace_id), 'user_id': str(context.user_id) if context.user_id else None})
    q = selection['quote']
    if (inputs['artifact_sha'] != selection['source_sha256'] or
            inputs['source_id'] != selection['source_id'] or inputs['edition_id'] != selection['edition_id'] or
            len(inputs['blocks']) != 1 or inputs['blocks'][0]['text'][q['start']:q['end']] != q['text']):
        raise ValueError('Selection differs from current retained input')
    check(cancel, deadline)
    queued = submit_once(jobs, payload, context=context, cancel=cancel, deadline=deadline)
    # A completed job is recoverable when a local export was interrupted. Do not
    # retry terminal/provider-unknown work here; J/G own that audited decision.
    state = jobs.wait(queued['run_id'], 0, context=context)
    result = state.get('result') or {}
    claim_ids = []
    if state['status'] == 'succeeded':
        # N returns statements and money rows too; only published claims belong
        # in the review receipt. The model never supplies these identifiers.
        rows = reader.execute('''SELECT c.id FROM fact.claim c
            JOIN core.record r ON r.id=c.id JOIN core.reading rd ON rd.id=r.reading_id
            WHERE c.id=ANY(%s::uuid[]) AND c.passage_id=%s AND rd.status='published'
            ORDER BY c.id''', (result.get('output_ids', []), selection['passage_id'])).fetchall()
        claim_ids = [str(row[0]) for row in rows]
    return dict(schema_version=1, run_id=str(queued['run_id']), status=state['status'],
                claim_ids=claim_ids, input_manifest_sha=selection['input_manifest_sha'],
                input_digest=payload['input_digest'], model=model, prompt_version=prompt_version)
