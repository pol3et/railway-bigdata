"""Retained intake must publish searchable exact text, replay, and roll back."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import threading
import time

import pytest

from railway_engine.documents.news.load import load
from railway_engine.documents.load.service import KeywordOnly
from railway_engine.documents.search.service import SearchService
from railway_engine.storage import Storage
from .test_html import URL, warc_bytes


@pytest.fixture
def retained(db, database, raw_root, tmp_path):
    from railway_engine.documents.parse.jobs import register_processors
    from railway_engine.jobs import Jobs

    manifest = Path(__file__).resolve().parents[3]/'src/railway_engine/bootstrap/quickstart-news.json'
    item = deepcopy(json.loads(manifest.read_text())['items'][0])
    source = '<html lang="de"><body><form><h1>Koralmbahn</h1><p>Die Koralmbahn feiert in zwei Städten.</p><button>Subscribe</button></form></body></html>'
    data = warc_bytes(source).replace(URL.encode(), item['handoff']['source_url'].encode())
    sha = hashlib.sha256(data).hexdigest()
    item.update(sha256=sha, byte_count=len(data))
    item['handoff']['artifact_sha256'] = sha
    source_root = raw_root/'originals'
    path = source_root/Storage.key(sha)
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    manifest = tmp_path/'news.json'
    manifest.write_text(json.dumps(dict(items=[item])))
    config = dict(capture_manifest=str(manifest), source_root=str(source_root), raw_root=str(raw_root),
                  capture_ids=[item['id']], output_dir=str(tmp_path))
    db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES(%s,%s,'news')",
               (item['source_key'], item['publisher']))
    register_processors(Jobs(database))
    storage = Storage(raw_root, db)
    return dict(db=db, storage=storage, config=config, manifest=manifest, item=item,
                original=path, cancel=threading.Event(), deadline=time.monotonic()+60)


def execute(h):
    return load(h['config'], connection=h['db'], storage=h['storage'],
                cancel=h['cancel'], deadline=h['deadline'])


def test_load_replays_exact_news_keyword_citations_and_capture_identity(retained):
    from railway_engine.documents.news.html import resolve_warc_region
    h = retained
    first = execute(h)['items'][0]
    assert first['published'] and first['page_count'] == 0 and first['passages'] == 2
    assert first['index']['chunks'] > 0 and first['index']['embeddings'] == 0
    search = SearchService(h['db'], embedder=KeywordOnly(), storage=h['storage'])
    hits = search.search_passages('Koralmbahn', document_id=first['document_id'])['hits']
    assert hits and all(p['page'] is None and p['display'] == 'excerpt' for p in hits)
    for text, region in h['db'].execute('SELECT p.text,e.original_locator FROM doc.passage p JOIN raw.evidence e ON e.id=p.evidence_id'):
        assert resolve_warc_region(h['original'].read_bytes(), h['item']['handoff']['source_url'],
                                   region['regions'][0]) == text
    before = h['db'].execute('SELECT (SELECT count(*) FROM core.reading),(SELECT count(*) FROM raw.fetch),(SELECT count(*) FROM doc.chunk)').fetchone()
    assert execute(h)['items'][0] == first
    assert h['db'].execute('SELECT (SELECT count(*) FROM core.reading),(SELECT count(*) FROM raw.fetch),(SELECT count(*) FROM doc.chunk)').fetchone() == before
    assert h['original'].is_file()
    assert h['db'].execute('SELECT count(*) FROM doc.page').fetchone()[0] == 0
    assert h['db'].execute('SELECT count(*) FROM ops.model_call').fetchone()[0] == 0
    request = h['db'].execute('SELECT request FROM raw.fetch').fetchone()[0]
    assert request['original_fetch_id'] == h['item']['fetch_id']
    assert request['original_rights_check_id'] == h['item']['rights_check_id']
    changed = deepcopy(h['item']); changed['rights_check_id'] = '00000000-0000-0000-0000-000000000001'
    h['manifest'].write_text(json.dumps(dict(items=[changed])))
    from railway_engine.storage.store import IntegrityError
    with pytest.raises(IntegrityError, match='metadata changed'):
        execute(h)


def test_preflight_refuses_missing_capture_rights_and_unreviewed_identity(retained):
    h = retained
    for field, value in [('display','full'), ('retention','metadata_only')]:
        changed = deepcopy(h['item']); changed['handoff'][field] = value
        h['manifest'].write_text(json.dumps(dict(items=[changed])))
        with pytest.raises(ValueError, match='rights or provenance'):
            execute(h)
    changed = deepcopy(h['item']); changed.pop('rights_check_id')
    h['manifest'].write_text(json.dumps(dict(items=[changed])))
    with pytest.raises(ValueError, match='rights or provenance'):
        execute(h)
    h['manifest'].write_text(json.dumps(dict(items=[h['item']])))
    changed = deepcopy(h['item'])
    changed.update(id='broadcaster-opening', source_key='document:broadcaster-opening', publisher='Austrian public broadcaster')
    changed['handoff']['source_url'] = 'https://orf.at/stories/3414238/'
    h['manifest'].write_text(json.dumps(dict(items=[changed])))
    h['config']['capture_ids'] = [changed['id']]
    h['db'].execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES(%s,%s,'document')",
                    (changed['source_key'],changed['publisher']))
    with pytest.raises(ValueError, match='Registered news identity'):
        execute(h)
    assert h['db'].execute('SELECT count(*) FROM ops.run').fetchone()[0] == 0


def test_index_failure_rolls_back_publication_and_preserves_original(retained, monkeypatch):
    from railway_engine.documents.publication.indexing import GenerationIndexer
    h = retained
    def interrupted(*args, **kwargs):
        raise RuntimeError('synthetic keyword publication failure')
    monkeypatch.setattr(GenerationIndexer, 'index_generation', interrupted)
    with pytest.raises(RuntimeError, match='synthetic keyword'):
        execute(h)
    assert h['db'].execute('SELECT (SELECT count(*) FROM doc.document),(SELECT count(*) FROM core.reading),(SELECT count(*) FROM doc.passage),(SELECT count(*) FROM raw.fetch),(SELECT count(*) FROM ops.run)').fetchone() == (0,0,0,0,0)
    assert h['original'].is_file()


def test_news_launch_is_explicit_and_uses_verified_keyword_loader(monkeypatch):
    from railway_engine.bootstrap import quickstart_news
    from infra.containers import quickstart
    from railway_engine.api.stream import bootstrap
    calls = []
    monkeypatch.setattr(quickstart, 'prepare', lambda root, lane: {'verified':lane})
    monkeypatch.setattr(bootstrap, 'local_environment', lambda env: env)
    monkeypatch.setattr(quickstart_news.subprocess, 'run', lambda cmd, **kw: calls.append((cmd,kw)))
    assert quickstart_news.main(['--lane','test-news']) == 0
    command, kwargs = calls[0]
    assert command[-6:] == ['--pull','never','keyword-loader','python','-m','railway_engine.bootstrap.quickstart_news']
    assert '--no-deps' in command
    assert kwargs['env']['verified'] == 'test-news'
    assert kwargs['env']['RAIL_LANE'] == 'test-news'
