"""Retained-byte import uses the public parser and registered family publisher."""
import hashlib
import json
import threading
import time
import pytest
from tests.engine.EP.conftest import database, db, store, pdf_bytes, handoff


def test_load_publishes_registered_inputs_and_retry_is_stable(db,store,pdf_bytes,handoff,tmp_path,monkeypatch):
    from railway_engine.documents.load.service import load
    from railway_engine.storage import Storage
    source=tmp_path/'source'; source.mkdir()
    sha=hashlib.sha256(pdf_bytes).hexdigest()
    original=source/Storage.key(sha); original.parent.mkdir(parents=True); original.write_bytes(pdf_bytes)
    manifest=tmp_path/'captures.json'
    manifest.write_text(json.dumps(dict(items=[dict(id='audit',sha256=sha,byte_count=len(pdf_bytes),handoff=handoff)])))
    cfg=dict(capture_manifest=str(manifest),source_root=str(source),raw_root=str(store.root),capture_ids=['audit'],output_dir=str(tmp_path/'output'))
    # Same-volume transfer is a separate tested step; put originals on the lane's drive here.
    on_drive=store.root/'incoming';on_drive.mkdir()
    path=on_drive/Storage.key(sha);path.parent.mkdir(parents=True);path.write_bytes(pdf_bytes)
    cfg['source_root']=str(on_drive)
    result=load(cfg,connection=db,storage=store,cancel=threading.Event(),deadline=time.monotonic()+90)
    item=result['items'][0]
    assert item['published'] and item['page_count']==3
    assert item['passages']>0 and item['input_manifest_sha'] and item['generation_manifest_sha']
    assert db.execute('SELECT captured_at FROM core.edition WHERE id=%s',(item['edition_id'],)).fetchone()[0].isoformat().startswith('2026-11-01T00:00:00')
    retry=load(cfg,connection=db,storage=store,cancel=threading.Event(),deadline=time.monotonic()+90)
    assert retry['items'][0]['document_id']==item['document_id']
    assert retry['items'][0]['generation_manifest_sha']==item['generation_manifest_sha']
    assert len(list((store.root/'sha256').rglob(sha)))==1
    changed=json.loads(manifest.read_text());changed['items'][0]['title']='Changed retained metadata'
    manifest.write_text(json.dumps(changed))
    from railway_engine.storage.store import IntegrityError
    with pytest.raises(IntegrityError,match='metadata changed'):
        load(cfg,connection=db,storage=store,cancel=threading.Event(),deadline=time.monotonic()+90)
    del changed['items'][0]['title'];manifest.write_text(json.dumps(changed))
    # A controlled recipe change reuses the capture/edition but publishes a new
    # immutable reading and generation. This is synthetic reparse evidence.
    from pathlib import Path
    from railway_engine.documents.load import service
    read_bytes=Path.read_bytes
    def changed_recipe(path):
        data=read_bytes(path)
        return data+b'\n# synthetic recipe revision\n' if path==Path(service.__file__) else data
    monkeypatch.setattr(Path,'read_bytes',changed_recipe)
    newer=load(cfg,connection=db,storage=store,cancel=threading.Event(),deadline=time.monotonic()+90)['items'][0]
    assert newer['fetch_id']==item['fetch_id'] and newer['edition_id']==item['edition_id']
    assert newer['document_id']==item['document_id'] and newer['generation_manifest_sha']!=item['generation_manifest_sha']
    # Explicit structural configuration must invalidate an R1 receipt and use
    # the existing parser's R2 reader. The fixture is synthetic, never evidence
    # of local Docling accuracy.
    from tests.engine.E.conftest import LayoutFixture
    from railway_engine.documents.parse import structure
    class LocalFixture(LayoutFixture):
        def __init__(self, artifacts_path):
            assert artifacts_path == str(tmp_path/'models')
    monkeypatch.setattr(structure, 'DoclingReader', LocalFixture)
    structural_cfg = dict(cfg, docling_artifacts_path=str(tmp_path/'models'))
    structural = load(structural_cfg, connection=db, storage=store,
                      cancel=threading.Event(), deadline=time.monotonic()+90)['items'][0]
    assert structural['fetch_id'] == item['fetch_id']
    assert structural['document_id'] == item['document_id']
    assert structural['generation_manifest_sha'] != newer['generation_manifest_sha']
    body = db.execute('SELECT body FROM raw.manifest WHERE sha256=%s',
                      (structural['input_manifest_sha'],)).fetchone()[0]
    assert body['recipe']['settings']['max_rung'] == 'R2'
    assert any(m['revision'] == 'synthetic-layout/1' for m in body['recipe']['models'])
    again = load(structural_cfg, connection=db, storage=store,
                 cancel=threading.Event(), deadline=time.monotonic()+90)['items'][0]
    assert again['generation_manifest_sha'] == structural['generation_manifest_sha']
