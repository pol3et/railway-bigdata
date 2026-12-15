"""Opt-in, transactional intake of reviewed retained news; no network or model."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from psycopg.types.json import Jsonb
import yaml

from railway_engine.documents.load.service import inventory, KeywordOnly, _verify
from railway_engine.documents.load.transfer import check, promote
from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.publication import canonical_json, stable_id
from railway_engine.documents.publication.indexing import GenerationIndexer
from railway_engine.documents.publication.lineage import parse_inputs
from railway_engine.storage import Storage
from railway_engine.storage.store import IntegrityError

from .html import VERSION
from .ports import NewsParser
from .publication import NewsPublisher

PROCESSOR = 'documents.news.load@1'


def load(config, *, connection, storage, cancel, deadline):
    """Import only already reviewed WARC identities, retaining capture provenance.

    Like PDF intake this is an explicit operator operation. Each article's parse,
    primary families, keyword index and completion receipt commit together.
    """
    check(cancel, deadline)
    inspected = inventory(config)
    if inspected['verified'] != len(inspected['items']):
        raise IntegrityError('Every selected news capture must verify before publication')
    if Path(config['raw_root']).resolve() != storage.root.resolve():
        raise ValueError('Configured raw root differs from storage')
    items = {i['id']: i for i in json.loads(Path(config['capture_manifest']).read_text())['items']}
    registry = Path(__file__).resolve().parents[4] / 'config/sources/documents.yaml'
    reviewed = {i['id']: i for i in yaml.safe_load(registry.read_text())['documents']}
    selected = [items[i['id']] for i in inspected['items']]
    # Preflight every identity and its captured policy before publishing any item.
    for item in selected:
        handoff = item['handoff']
        seed = reviewed.get(item['id'], {})
        if (seed.get('source_kind') != 'news' or seed.get('url') != handoff['source_url']
                or item.get('source_key') != 'document:' + item['id']):
            raise ValueError('Reviewed news identity is missing or differs')
        if (handoff['media_type'] != 'application/warc' or handoff['pages'] is not None
                or handoff['retention'] != 'original_bytes' or handoff['display'] != 'excerpt'
                or not item.get('rights_check_id') or not item.get('fetch_id')):
            raise ValueError('Retained news capture rights or provenance are missing or incompatible')
        row = connection.execute('SELECT kind,publisher_label FROM raw.source WHERE source_key=%s',
                                 (item['source_key'],)).fetchone()
        if row != ('news', seed['publisher']):
            raise ValueError('Registered news identity is missing or differs; review before recapture')
    result = dict(schema_version=1, items=[])
    for item in selected:
        check(cancel, deadline)
        with connection.transaction():
            result['items'].append(_load_one(config, item, connection, storage, cancel, deadline))
    return result


def _load_one(config, item, db, storage, cancel, deadline):
    handoff = deepcopy(item['handoff'])
    sha = item['sha256']
    recipe = hashlib.sha256(Path(__file__).read_bytes() + VERSION.encode()).hexdigest()
    identity = stable_id(PROCESSOR, handoff['source_url'], sha, handoff['captured_at'], recipe)
    capture_digest = hashlib.sha256(canonical_json(item)).hexdigest()
    db.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (identity,))
    prior = db.execute("SELECT result,payload FROM ops.run WHERE id=%s AND status='succeeded'",
                       (identity,)).fetchone()
    if prior:
        if prior[1].get('capture_digest') != capture_digest:
            raise IntegrityError('Retained news metadata changed for an existing import identity')
        _verify(config['raw_root'], sha, item['byte_count'])
        return prior[0]
    workspace = str(db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0])
    handoff['context'] = dict(workspace_id=workspace, user_id=None, conversation_id=None,
        agent_run_id=None, turn_id=None, root_run_id=None, request_id=str(uuid4()))
    validate('handoff', handoff)
    source = str(db.execute('SELECT id FROM raw.source WHERE source_key=%s',
                            (item['source_key'],)).fetchone()[0])
    db.execute("""INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref)
      VALUES(%s,'doc_writer','doc','retained-news','admin',1,'{}',900,10,'retained-news','{}','{}','none',1,'none','{}','railway_engine.documents.news.load:load','tests/engine/N/test_load.py') ON CONFLICT DO NOTHING""", (PROCESSOR,))
    db.execute("""INSERT INTO ops.run(id,processor_key,workspace_id,trigger,requested_by_kind,lane,queue_key,priority,idempotency_key,payload,max_attempts)
      VALUES(%s,%s,%s,'manual','system','doc','retained-news',50,%s,%s,1)""",
      (identity, PROCESSOR, workspace, identity, Jsonb(dict(capture_id=item['id'], capture_digest=capture_digest))))
    try:
        _verify(config['raw_root'], sha, item['byte_count'])
    except FileNotFoundError:
        promote(config['source_root'], config['raw_root'], sha, item['byte_count'],
                mount_marker=storage.marker, cancel=cancel, deadline=deadline)
    db.execute('SELECT raw.storage_register(%s)', (Jsonb(dict(sha256=sha, storage_key=Storage.key(sha),
        byte_count=item['byte_count'], media_type='application/warc', source_id=source,
        artifact_class='warc', durability='original', retention_class='original', run_id=identity)),))
    retained = db.execute("""SELECT id FROM raw.fetch WHERE source_id=%s AND requested_uri=%s
      AND artifact_sha=%s AND captured_at=%s AND request->>'original_fetch_id'=%s
      ORDER BY id LIMIT 1""", (source, handoff['source_url'], sha, handoff['captured_at'], item['fetch_id'])).fetchone()
    fetch = str(retained[0]) if retained else str(db.execute("""INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at)
      VALUES(%s,%s,%s,%s,'manual','local_import','new_bytes',%s,%s) RETURNING id""",
      (source, identity, handoff['source_url'], Jsonb(dict(original_fetch_id=item['fetch_id'],
       original_rights_check_id=item['rights_check_id'], retained_policy={k: handoff[k] for k in
       ('rights_case','retention','display')}, capture_digest=capture_digest)), sha, handoff['captured_at'])).fetchone()[0])
    db.execute("""INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain)
      VALUES(%s,'retained-news','1',%s,'documents') ON CONFLICT DO NOTHING""", (source, item['title']))
    dataset = str(db.execute("SELECT id FROM core.dataset WHERE source_id=%s AND publisher_code='retained-news' AND release_lineage='1'", (source,)).fetchone()[0])
    edition = str(db.execute('SELECT core.register_edition(%s)', (Jsonb(dict(dataset_id=dataset,
        edition_key=sha+':'+handoff['captured_at'], first_fetch_id=fetch, captured_basis='captured',
        completeness='partial', scope={})),)).fetchone()[0])
    parser = NewsParser(storage, handoff, run_id=identity)
    policy = dict(mode='batch', max_rung='R1', vision_token_budget=0, deadline_s=900)
    draft = parser.parse_structure(sha, dict(media_type='application/warc',
        language_hint=handoff['language_hint'], doc_type_hint=handoff['doc_type_hint'], page_range=None), policy)
    if not draft['blocks']:
        raise ValueError('Retained news has no publishable text')
    check(cancel, deadline)
    context = dict(edition_id=edition, processor_key='doc.parse@1', processor_version='1',
                   config_digest=recipe, role='primary', context=handoff['context'])
    body = parse_inputs(draft, dict(artifact_sha=sha, renderer_version='unpaginated/1', pages=[]),
                        context, settings=dict(capture_id=item['id'], policy=policy), code_path=__file__)
    current = db.execute('SELECT generation_manifest_sha FROM doc.document WHERE edition_id=%s AND artifact_sha=%s', (edition, sha)).fetchone()
    published = NewsPublisher(db, storage).publish(handoff, edition, identity,
        input_manifest=body, family_update=dict(families=['passages','tables'], pages=None,
        expected_manifest_sha=current[0] if current else None), reading_context=context, prepared=parser.prepared)
    document, head = db.execute('SELECT id,generation_manifest_sha FROM doc.document WHERE edition_id=%s AND artifact_sha=%s', (edition, sha)).fetchone()
    families = db.execute("SELECT body->'families' FROM raw.manifest WHERE sha256=%s", (head,)).fetchone()[0]
    encoder = KeywordOnly()
    index = GenerationIndexer(db, storage, embedder=encoder).index_generation(str(document),
        families['passages'], families['tables'], dict(embedding_model=encoder.model,
        model_revision=encoder.revision, keyword_engine='builtin'))
    check(cancel, deadline)
    final_head = db.execute('SELECT generation_manifest_sha FROM doc.document WHERE id=%s', (document,)).fetchone()[0]
    result = dict(id=item['id'], sha256=sha, fetch_id=fetch, original_fetch_id=item['fetch_id'],
        original_rights_check_id=item['rights_check_id'], edition_id=edition, document_id=str(document),
        captured_at=handoff['captured_at'], published=published['status']=='text_ready', page_count=0,
        passages=len(draft['blocks']), parse_result=published['parse_result'], index=index,
        generation_manifest_sha=final_head, retrieval='builtin keyword; dense embeddings unavailable')
    db.execute("UPDATE ops.run SET status='succeeded',final=true,finished_at=clock_timestamp(),result=%s WHERE id=%s", (Jsonb(result), identity))
    return result
