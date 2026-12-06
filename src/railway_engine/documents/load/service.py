"""Inspect capture identity without inventing publication, page counts or dates."""
import hashlib
import json
import os
from pathlib import Path
import stat

from railway_engine.data_root import expand
from railway_engine.storage import Storage
from railway_engine.storage.store import IntegrityError
from .transfer import check

CONFIG_KEYS = {'capture_manifest', 'source_root', 'raw_root', 'capture_ids', 'output_dir'}
OPTIONAL_CONFIG_KEYS = {'docling_artifacts_path'}


class PublicationUnavailable(RuntimeError):
    """Publication needs an explicit database and verified storage."""


def read_config(path):
    config = json.loads(Path(path).read_text())
    if (not isinstance(config, dict) or not CONFIG_KEYS <= set(config)
            or set(config) - CONFIG_KEYS - OPTIONAL_CONFIG_KEYS):
        raise ValueError('Document load configuration has unexpected or missing keys')
    if not isinstance(config['capture_ids'], list) or not config['capture_ids'] or len(set(config['capture_ids'])) != len(config['capture_ids']):
        raise ValueError('Choose unique capture IDs')
    for key in (CONFIG_KEYS - {'capture_ids'}) | (set(config) & OPTIONAL_CONFIG_KEYS):
        if isinstance(config[key], str):
            # ${RAIL_DATA_ROOT} and ~ are expanded; the result must still be absolute.
            config[key] = expand(config[key])
        if not isinstance(config[key], str) or not Path(config[key]).is_absolute():
            raise ValueError('Document intake paths must be absolute')
    return config


def _verify(root, sha, count):
    """Walk below the trusted root without accepting symlink components."""
    fd = os.open(Path(root).resolve(strict=True), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in Storage.key(sha).split('/')[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = child
        with os.fdopen(os.open(sha, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise IntegrityError('Capture is not a regular file')
            if hashlib.file_digest(stream, 'sha256').hexdigest() != sha or stream.tell() != count or count <= 0:
                raise IntegrityError('Capture size or hash differs')
    finally:
        os.close(fd)


def inventory(config):
    """Byte verification is not database registration or document readiness."""
    manifest = json.loads(Path(config['capture_manifest']).read_text())
    items = manifest['items']; by_id = {row['id']: row for row in items}
    selected = config['capture_ids']
    if len(by_id) != len(items) or len(set(selected)) != len(selected) or set(selected) - set(by_id):
        raise ValueError('Capture identities are missing or duplicated')
    rows = []
    for identity in selected:
        item = by_id[identity]; handoff = item.get('handoff') or {}
        sha, count = item['sha256'], item['byte_count']
        Storage.key(sha)
        if handoff.get('artifact_sha256') != sha or type(count) is not int or count < 0:
            raise ValueError('Capture metadata disagrees with its handoff')
        row = dict(id=identity, sha256=sha, byte_count=count, fetch_id=item.get('fetch_id'),
                   captured_at=handoff.get('captured_at'), doc_type='audit_report' if handoff.get('doc_type_hint') == 'audit' else handoff.get('doc_type_hint'),
                   page_count=None, published=False, status='missing')
        # A resumed import may already have promoted the only available copy.
        for root in dict.fromkeys((config['raw_root'], config['source_root'])):
            try:
                _verify(root, sha, count)
                row['status'] = 'verified'; break
            except FileNotFoundError:
                continue
            except (OSError, IntegrityError):
                row['status'] = 'integrity_failed'; break
        rows.append(row)
    return dict(schema_version=1, items=rows, verified=sum(r['status']=='verified' for r in rows),
                publication='not attempted')


def load(config, *, connection, storage, cancel, deadline):
    """Import retained PDF captures through the registered input/family publisher.

    This is an operator operation, not a network acquisition or claim-model job.
    An explicit local model path enables the existing R2 structural reader;
    otherwise R1 uses the text layer. Unqualified pages stay visible.
    """
    check(cancel, deadline)
    inspected=inventory(config)
    if connection is None or storage is None:
        raise PublicationUnavailable('An explicit publication connection and storage are required')
    if Path(config['raw_root']).resolve()!=storage.root.resolve():
        raise ValueError('Configured raw root differs from storage')
    if inspected['verified']!=len(inspected['items']):
        raise IntegrityError('Every selected retained capture must verify before publication')
    items={i['id']:i for i in json.loads(Path(config['capture_manifest']).read_text())['items']}
    result=dict(schema_version=1,items=[])
    for selected in inspected['items']:
        check(cancel,deadline)
        with connection.transaction():
            result['items'].append(_load_one(config,items[selected['id']],connection,storage,cancel,deadline))
    out=Path(config['output_dir']);out.mkdir(parents=True,exist_ok=True)
    pending=out/'loaded.partial.json';pending.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');pending.replace(out/'loaded.json')
    return result


class KeywordOnly:
    # The indexer records embedding failures and publishes only real lexical chunks.
    from railway_engine.documents.search.embeddings import MODEL as model, REVISION as revision, DIMENSION as dimension
    def encode(self,texts): raise RuntimeError('Local embeddings are not configured')


def _load_one(config,item,db,storage,cancel,deadline):
    from copy import deepcopy
    from urllib.parse import urlsplit
    from uuid import uuid4
    from psycopg.types.json import Jsonb
    from railway_engine.documents.parse import DocumentParser,DocumentPublisher
    from railway_engine.documents.parse.publication import stable_id
    from railway_engine.documents.parse.service import empty_or_normalize
    from railway_engine.documents.images import PageImages,renderer_config
    from railway_engine.documents.publication.lineage import parse_inputs
    from railway_engine.documents.publication.indexing import GenerationIndexer
    from .transfer import promote
    import time

    handoff=deepcopy(item['handoff']);sha=item['sha256']
    if handoff['media_type']!='application/pdf': raise ValueError('This retained loader accepts PDF; use the existing news pipeline for HTML')
    url=handoff['source_url'];host=urlsplit(url).hostname
    if not host or urlsplit(url).scheme not in ('https','http'): raise ValueError('Capture URL is invalid')
    reader_settings=dict(max_rung='R2' if config.get('docling_artifacts_path') else 'R1',
                         docling_artifacts_path=config.get('docling_artifacts_path'))
    recipe=hashlib.sha256(Path(__file__).read_bytes()+json.dumps(reader_settings,sort_keys=True).encode()).hexdigest()
    identity=stable_id('documents.load/1',url,sha,handoff['captured_at'],recipe)
    db.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(identity,))
    capture_digest=hashlib.sha256(json.dumps(item,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    prior=db.execute('SELECT result,payload FROM ops.run WHERE id=%s AND status=\'succeeded\'',(identity,)).fetchone()
    if prior:
        if prior[1].get('capture_digest')!=capture_digest:
            raise IntegrityError('Retained capture metadata changed for an existing import identity')
        _verify(config['raw_root'],sha,item['byte_count'])
        return prior[0]
    workspace=str(db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0])
    handoff['context']=dict(workspace_id=workspace,user_id=None,conversation_id=None,agent_run_id=None,
        turn_id=None,root_run_id=None,request_id=str(uuid4()))
    handoff.update(conversation_id=None,turn_id=None,doc_type_hint='audit_report' if handoff.get('doc_type_hint')=='audit' else handoff.get('doc_type_hint'))
    import yaml
    registry=Path(__file__).resolve().parents[4]/'config/sources/documents.yaml'
    configured=next((r for r in yaml.safe_load(registry.read_text())['documents'] if r['id']==item['id'] and r['url']==url),{})
    source_key='retained:'+hashlib.sha256(url.encode()).hexdigest()
    db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES(%s,%s,'document') ON CONFLICT(source_key) DO NOTHING",
        (source_key,item.get('publisher') or configured.get('publisher') or host))
    source=str(db.execute('SELECT id FROM raw.source WHERE source_key=%s',(source_key,)).fetchone()[0])
    db.execute("""INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref)
      VALUES('documents.load@1','doc_writer','doc','retained-import','admin',1,'{}',900,10,'retained-import','{}','{}','none',1,'none','{}','railway_engine.documents.load.service:load','tests/engine/DL') ON CONFLICT DO NOTHING""")
    db.execute("""INSERT INTO ops.run(id,processor_key,workspace_id,trigger,requested_by_kind,lane,queue_key,priority,idempotency_key,payload,max_attempts)
      VALUES(%s,'documents.load@1',%s,'manual','system','doc','retained-import',50,%s,%s,1)""",
      (identity,workspace,identity,Jsonb(dict(capture_id=item['id'],sha256=sha,capture_digest=capture_digest))))
    try: _verify(config['raw_root'],sha,item['byte_count'])
    except FileNotFoundError:
        promote(config['source_root'],config['raw_root'],sha,item['byte_count'],mount_marker=storage.marker,cancel=cancel,deadline=deadline)
    db.execute('SELECT raw.storage_register(%s)',(Jsonb(dict(sha256=sha,storage_key=Storage.key(sha),byte_count=item['byte_count'],
        media_type=handoff['media_type'],source_id=source,artifact_class='document_original',durability='original',retention_class='original',run_id=identity)),))
    # Reprocessing retained bytes is not another capture occurrence. Preserve
    # the first local-import fetch when a new recipe reparses the same capture.
    retained=db.execute("""SELECT id FROM raw.fetch WHERE source_id=%s AND requested_uri=%s
      AND capture_kind='local_import' AND artifact_sha=%s AND captured_at=%s
      AND request->>'original_fetch_id' IS NOT DISTINCT FROM %s ORDER BY id LIMIT 1""",
      (source,url,sha,handoff['captured_at'],item.get('fetch_id'))).fetchone()
    fetch=str(retained[0]) if retained else str(db.execute("""INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at)
      VALUES(%s,%s,%s,%s,'manual','local_import','new_bytes',%s,%s) RETURNING id""",
      (source,identity,url,Jsonb(dict(original_fetch_id=item.get('fetch_id'),import_recipe=recipe)),sha,handoff['captured_at'])).fetchone()[0])
    db.execute("INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES(%s,'retained','1',%s,'documents') ON CONFLICT(source_id,publisher_code,release_lineage) DO NOTHING",
        (source,item.get('title') or item['id']))
    dataset=str(db.execute("SELECT id FROM core.dataset WHERE source_id=%s AND publisher_code='retained' AND release_lineage='1'",(source,)).fetchone()[0])
    edition=str(db.execute('SELECT core.register_edition(%s)',(Jsonb(dict(dataset_id=dataset,edition_key=sha+':'+handoff['captured_at'],first_fetch_id=fetch,captured_basis='captured',completeness='partial',scope={})),)).fetchone()[0])
    current=db.execute('SELECT generation_manifest_sha FROM doc.document WHERE edition_id=%s AND artifact_sha=%s',(edition,sha)).fetchone()
    policy=dict(mode='batch',max_rung=reader_settings['max_rung'],vision_token_budget=0,deadline_s=max(1,min(900,int(deadline-time.monotonic()))))
    parser=DocumentParser(storage,handoff,run_id=identity,artifacts_path=reader_settings['docling_artifacts_path'])
    hints=dict(media_type='application/pdf',language_hint=handoff.get('language_hint'),doc_type_hint=handoff.get('doc_type_hint'),page_range=handoff.get('pages'))
    draft=parser.parse_structure(sha,hints,policy);check(cancel,deadline)
    images=PageImages(storage,actor_context=handoff['context'],run_id=identity).render_pages(sha,renderer_config());check(cancel,deadline)
    ctx=dict(edition_id=edition,processor_key='documents.load@1',processor_version='1',config_digest=recipe,role='primary',context=handoff['context'])
    body=parse_inputs(draft,images,ctx,settings=dict(reader_settings,capture_id=item['id']),code_path=__file__)
    published=DocumentPublisher(db,storage,policy=policy,doc_type=handoff['doc_type_hint'] if handoff['doc_type_hint'] in ('audit_report','procurement_notice') else 'report').publish_document(
        draft,images,empty_or_normalize(draft,publisher_family='retained',locale=handoff.get('language_hint') or 'und'),ctx,
        input_manifest=body,family_update=dict(families=['passages','tables'],pages=None,expected_manifest_sha=current[0] if current else None))
    row=db.execute('SELECT d.id,d.generation_manifest_sha,r.input_manifest_sha FROM doc.document d JOIN core.reading r ON r.edition_id=d.edition_id WHERE r.id=%s',(published['parse_run_id'],)).fetchone()
    if row is None: raise ValueError('No published document; retained capture has no readable text')
    document,head,input_sha=map(str,row)
    families=db.execute('SELECT body->\'families\' FROM raw.manifest WHERE sha256=%s',(head,)).fetchone()[0]
    encoder=KeywordOnly()
    index=GenerationIndexer(db,storage,embedder=encoder).index_generation(document,families['passages'],families['tables'],
        dict(embedding_model=encoder.model,model_revision=encoder.revision,keyword_engine='builtin'))
    check(cancel,deadline)
    final_head=db.execute('SELECT generation_manifest_sha FROM doc.document WHERE id=%s',(document,)).fetchone()[0]
    result=dict(id=item['id'],sha256=sha,byte_count=item['byte_count'],fetch_id=fetch,edition_id=edition,document_id=document,
        captured_at=handoff['captured_at'],published=published['status']=='text_ready',page_count=len(draft['pages']),passages=len(draft['blocks']),
        input_manifest_sha=input_sha,generation_manifest_sha=final_head,parse_result=published,index=index,
        failed_pages=[p['page_no'] for p in draft['pages'] if p['status']=='failed'],
        text_unavailable_pages=published['text_unavailable_pages'],retrieval='builtin keyword; dense embeddings unavailable')
    db.execute("UPDATE ops.run SET status='succeeded',final=true,finished_at=clock_timestamp(),result=%s WHERE id=%s",(Jsonb(result),identity))
    return result
