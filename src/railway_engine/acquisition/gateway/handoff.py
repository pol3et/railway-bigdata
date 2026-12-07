"""Canonical document continuation, separate from R's immutable result envelope."""
from dataclasses import asdict
from datetime import UTC

from railway_engine.db.time import CanonicalWriter
from railway_engine.jobs.registry import PRIORITIES


def document_handoff(ctx, payload, sha, capture, trigger):
    from railway_engine.documents.parse.contracts import validate
    value = {
        'artifact_sha256': sha, 'media_type': capture['media_type'],
        'source_url': payload['item']['url'],
        'captured_at': capture['captured_at'].astimezone(UTC).isoformat().replace('+00:00','Z'),
        'language_hint': None, 'doc_type_hint': None,
        'retention': capture['retention'] or 'original_bytes',
        'display': capture['display'] or 'excerpt', 'rights_case': capture['rights_case'] or 'R3',
        'priority_class': next(k for k,v in PRIORITIES.items() if v == ctx.claim.run['priority']),
        'trigger': 'on_request' if trigger == 'on_request' else 'batch',
        'pages': payload.get('pages'),
        'conversation_id': str(ctx.request.conversation_id) if ctx.request.conversation_id else None,
        'turn_id': str(ctx.request.turn_id) if ctx.request.turn_id else None,
        'context': {k:str(v) if v is not None else None for k,v in asdict(ctx.request).items()},
    }
    validate('handoff', value)
    return value


def register_document_edition(db, payload, capture):
    """Called under acq_writer, inside the job's publication fence."""
    source, key = payload['source_id'], payload['item']['url']
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ('document-dataset:' + source + ':' + key,))
    dataset = db.execute("SELECT id FROM core.dataset WHERE source_id=%s AND publisher_code=%s AND release_lineage='1'", (source,key)).fetchone()
    writer = CanonicalWriter(db)
    dataset_id = dataset['id'] if dataset else writer.create_dataset({
        'source_id':source,'publisher_code':key,'release_lineage':'1','title':key,'domain':'documents'})
    edition_id = writer.register_edition({'dataset_id':str(dataset_id), 'edition_key':str(capture['id']),
        'first_fetch_id':str(capture['id']), 'captured_basis':'captured', 'scope':{}, 'completeness':'partial'})
    return db.execute('SELECT captured_at FROM core.edition WHERE id=%s', (edition_id,)).fetchone()['captured_at']


def continuation_payload(processor_key, handoff):
    if processor_key == 'doc.page_images@1':
        from railway_engine.documents.images import renderer_config
        return {'artifact_sha':handoff['artifact_sha256'], 'renderer_config':renderer_config()}
    return handoff


def document_processors(media_type, trigger, *, fetch_processor='acq.fetch@1'):
    """Native inputs use the registered parse pair; page images remain PDF-only."""
    parse = 'doc.parse_on_request@1' if trigger == 'on_request' else 'doc.parse@1'
    if trigger == 'on_request' and fetch_processor == 'acq.fetch@2':
        parse = 'doc.parse_on_request@2'
    if media_type == 'application/pdf':
        return ['doc.page_images@1', parse]
    if media_type == 'application/warc':
        return [parse]
    from railway_engine.documents.native.policy import enabled, media_types
    return [parse] if enabled() and media_type in media_types() else []
