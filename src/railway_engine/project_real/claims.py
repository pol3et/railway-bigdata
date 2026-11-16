"""One-passage submission through N and J; J owns durable duplicate detection."""
from railway_engine.documents.news.service import claim_payload
from .selection import check, validate_selection


def extract(selection, *, jobs, reader, storage, context, model, prompt_version, cancel, deadline):
    check(cancel, deadline)
    validate_selection(selection)
    payload = claim_payload(reader, storage, selection['reading_id'], [selection['passage_id']],
        model=model, prompt_version=prompt_version,
        actor_context={'workspace_id': str(context.workspace_id),
                       'user_id': str(context.user_id) if context.user_id else None})
    check(cancel, deadline)
    queued = jobs.submit('doc.claim_extract@1', payload, 'scheduled', context=context)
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
