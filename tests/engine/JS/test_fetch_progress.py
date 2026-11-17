from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb

from railway_engine.jobs.bootstrap import setup


@pytest.fixture
def progress_fixture(jobs, identity, tmp_path):
    setup(jobs)
    with jobs.connection() as db:
        source = str(db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic progress','document') RETURNING id",(uuid4().hex,)).fetchone()['id'])
    payload = dict(source_id=source, item=dict(item_key='synthetic', url='https://public.example/test.pdf', method='GET', params={}),
                   window='snapshot:synthetic', artifact_class='document_original')
    root = jobs.submit('acq.fetch@2',payload,'interactive',context=identity,trigger='on_request')
    request = dict(request_id=str(identity.request_id), root_run_id=root['run_id'],refusal_code=None)
    from railway_engine.storage import Storage
    marker = tmp_path/'README.md'; marker.touch(); raw = tmp_path/'raw'; raw.mkdir()
    with jobs.connection() as db:
        sha = Storage(raw,db,mount_marker=marker).put(BytesIO(b'Synthetic PDF'),
            dict(source_id=source,artifact_class='document_original',durability='original',retention_class='original',run_id=None,media_type='application/pdf'))['sha256']
    def capture():
        claim = jobs.claim('progress-test',lanes=['net'],queue_keys=['net'])
        with jobs.connection() as db:
            row = db.execute("""INSERT INTO raw.fetch(source_id,run_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
                VALUES(%s,%s,'synthetic','https://public.example/test.pdf','{}','on_request','http','new_bytes',%s) RETURNING id,captured_at""",
                (source,claim.run['id'],sha)).fetchone()
            dataset = db.execute("INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES(%s,'synthetic','1','Synthetic','documents') RETURNING id",(source,)).fetchone()['id']
            edition = db.execute("INSERT INTO core.edition(dataset_id,edition_key,first_fetch_id,captured_basis,scope,completeness,captured_at) VALUES(%s,%s,%s,'captured','{}','partial',%s) RETURNING id",(dataset,str(row['id']),row['id'],row['captured_at'])).fetchone()['id']
        result = dict(kind='new_bytes',artifact_sha=sha,http_status=200,headers_subset={},handoff=None,fetch_id=str(row['id']))
        jobs.complete(claim,result)
        return row, edition
    return SimpleNamespace(jobs=jobs,ctx=identity,request=request,source=source,payload=payload,sha=sha,capture=capture)


def progress(x):
    from railway_engine.acquisition.requests.progress import read_progress
    with x.jobs.connection() as db:
        return read_progress(db,x.request,x.ctx)


def test_queued_fetching_and_stored_without_parser(progress_fixture):
    x = progress_fixture
    assert progress(x)['state'] == 'queued'
    x.capture()
    result = progress(x)
    assert result['state'] == 'stored' and result['terminal'] is True
    assert result['reading_id'] is None and 'parser' in result['message'].lower()


def test_cancelled_job_is_terminal_without_exposing_worker_detail(progress_fixture):
    x = progress_fixture
    x.jobs.cancel(x.request['root_run_id'],context=x.ctx)
    result = progress(x)
    assert result['state'] == 'failed' and result['terminal']
    assert result['error_code'] == 'CANCELLED'


def test_same_hash_from_another_capture_is_never_ready(progress_fixture):
    x = progress_fixture; _, edition = x.capture()
    with x.jobs.connection() as db:
        other = db.execute("INSERT INTO core.edition(dataset_id,edition_key,captured_basis,scope,completeness,captured_at) SELECT dataset_id,'other','captured','{}','partial',clock_timestamp() FROM core.edition WHERE id=%s RETURNING id",(edition,)).fetchone()['id']
        db.execute("INSERT INTO doc.document(edition_id,artifact_sha,doc_type) VALUES(%s,%s,'report')",(other,x.sha))
    assert progress(x)['state'] == 'stored'
    assert progress(x)['document_id'] is None


def test_policy_refusal_uses_a_safe_reason(jobs,identity):
    from railway_engine.acquisition.requests.progress import read_progress
    with jobs.connection() as db:
        result = read_progress(db,dict(refusal_code='ROBOTS_DENIED'),identity)
    assert result['state'] == 'failed' and result['terminal']
    assert 'permission' in result['message'].lower()
