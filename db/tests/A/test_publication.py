from pathlib import Path
from uuid import uuid4
from io import BytesIO
import pytest
import psycopg
from psycopg.types.json import Jsonb

FIXTURES=Path(__file__).resolve().parents[2]/'../tests/fixtures/A'


def setup_capture(db, tmp_path, data=None):
    from railway_engine.acquisition.stats import prepare_sources, register_processor
    from railway_engine.storage import Storage
    prepare_sources(db)
    register_processor(db)
    source=db.execute("SELECT id FROM raw.source WHERE source_key='ksh-statistics'").fetchone()[0]
    # Real R store, test mount marker; no filesystem or provider stand-in.
    marker=tmp_path/'README.md'; marker.write_text('Synthetic test drive')
    raw=tmp_path/'raw';raw.mkdir()
    store=Storage(raw,db,mount_marker=marker)
    data=data or (FIXTURES/'national.csv').read_bytes()
    artifact=store.put(BytesIO(data),dict(source_id=str(source),artifact_class='publisher_response',durability='original',retention_class='original',run_id=None,media_type='text/csv'))
    fetch=db.execute("""INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
        VALUES (%s,'sza0016:data','https://www.ksh.hu/stadat_files/sza/en/sza0016.csv','{}','manual','http','new_bytes',%s) RETURNING id""",(source,artifact['sha256'])).fetchone()[0]
    return store,source,fetch,artifact


def test_repeat_parse_no_new_reading(db,tmp_path):
    from railway_engine.acquisition.stats import parse_bytes, publish_batch
    store,source,fetch,artifact=setup_capture(db,tmp_path)
    batch=parse_bytes((FIXTURES/'national.csv').read_bytes(),'sza0016')
    first=publish_batch(db,batch,source_id=source,fetch_id=fetch)
    again=publish_batch(db,batch,source_id=source,fetch_id=fetch)
    assert first['reading_id']==again['reading_id']
    assert db.execute('SELECT count(*) FROM core.reading').fetchone()[0]==1
    assert db.execute('SELECT count(*) FROM stats.observation').fetchone()[0]==50
    assert db.execute("SELECT value_num,value_raw FROM stats.observation WHERE period_key='2023' AND value_num=10403").fetchone()==(10403,'10 403')
    assert db.execute('SELECT count(*) FROM stats.edition_observation').fetchone()[0]==50


def test_killed_at_publication_rolls_back(db,tmp_path):
    from railway_engine.acquisition.stats import parse_bytes, publish_batch
    store,source,fetch,artifact=setup_capture(db,tmp_path)
    batch=parse_bytes((FIXTURES/'national.csv').read_bytes(),'sza0016')
    with pytest.raises(RuntimeError),db.transaction():
        publish_batch(db,batch,source_id=source,fetch_id=fetch)
        raise RuntimeError('Simulate killed publication before outer commit')
    assert db.execute('SELECT count(*) FROM core.reading').fetchone()[0]==0
    assert db.execute('SELECT count(*) FROM stats.observation').fetchone()[0]==0
    assert publish_batch(db,batch,source_id=source,fetch_id=fetch)['record_count']==50


def test_unknown_schema_pauses_source(db,tmp_path):
    from railway_engine.acquisition.stats import parse_capture, SchemaDrift
    store,source,fetch,artifact=setup_capture(db,tmp_path,b'Changed;header\n2023;10\n')
    with pytest.raises(SchemaDrift):
        parse_capture(db,store,source_id=source,fetch_id=fetch,dataset='sza0016',actor_context={'workspace_id':str(db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]),'user_id':None})
    assert db.execute("SELECT paused_until>now() FROM ops.host_budget WHERE host='www.ksh.hu'").fetchone()[0]
    assert db.execute('SELECT count(*) FROM core.reading').fetchone()[0]==0
