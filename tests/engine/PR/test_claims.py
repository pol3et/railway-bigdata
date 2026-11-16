import time
import pytest
from uuid import UUID, uuid4
from railway_engine.jobs.runner import JobContext


def test_submission_only_selected_passage_and_resume(selection, monkeypatch):
    from railway_engine.project_real import claims
    seen = []
    def payload(reader, storage, reading, passages, **kw):
        seen.append((reading, passages)); return dict(reading_id=reading, passage_ids=passages,
            model=kw['model'], prompt_version=kw['prompt_version'], input_digest='d'*64, role='doc.claim_extract')
    monkeypatch.setattr(claims, 'claim_payload', payload)
    class Jobs:
        def submit(self, processor, body, priority, **kwargs):
            assert processor == 'doc.claim_extract@1'
            assert body['passage_ids'] == [selection['passage_id']]
            return {'run_id': str(uuid4()), 'duplicate_of': None}
        def wait(self, run_id, timeout_s, *, context):
            return dict(status='queued', result=None)
    result = claims.extract(selection, jobs=Jobs(), reader=None, storage=None,
        context=JobContext(uuid4(), uuid4()), model='synthetic', prompt_version='PR/1',
        cancel=None, deadline=time.monotonic()+30)
    assert result['status'] == 'queued' and result['claim_ids'] == []
    assert seen == [(selection['reading_id'], [selection['passage_id']])]
    assert result['input_manifest_sha'] == selection['input_manifest_sha']


def test_expired_submission_no_work(selection):
    from railway_engine.project_real.claims import extract
    from railway_engine.project_real.selection import PrerequisiteMissing
    with pytest.raises(PrerequisiteMissing, match='deadline'):
        extract(selection, jobs=None, reader=None, storage=None, context=None,
                model='synthetic', prompt_version='PR/1', cancel=None, deadline=0)


def test_worker_wires_real_budget_and_only_claim_queue():
    from railway_engine.project_real.worker import make_worker
    gateway = type('Gateway', (), {'room_left': lambda self, role: {'money_left':0}})()
    worker = make_worker('postgresql://unused', gateway=gateway, backend='thin-ledger')
    assert worker.jobs.budget == gateway.room_left
    assert worker.lanes == ['model'] and worker.queue_keys == ['batch.doc.claim_extract']
    assert worker.context_factory == 'railway_engine.jobs.components:handler_context'
    with pytest.raises(ValueError): make_worker('unused', gateway=None)


def test_real_gateway_scripted_claim_and_durable_resume(harness, selection):
    from railway_engine.project_real.claims import extract
    from tests.engine.N.test_publication import publish_html, request, run_claim
    from tests.engine.N.test_checks import extraction
    h = harness
    published, handoff, edition = publish_html(h)
    payload = request(h, published)
    text = h['db'].execute('SELECT text FROM doc.passage WHERE id=%s', (payload['passage_ids'][0],)).fetchone()[0]
    selected = selection | dict(reading_id=published['parse_run_id'], passage_id=payload['passage_ids'][0],
        source_sha256=handoff['artifact_sha256'], quote=dict(text=text,start=0,end=len(text)))
    kwargs = dict(jobs=h['jobs'], reader=h['db'], storage=h['storage'], context=h['context'],
                  model='synthetic', prompt_version='N-test/1', cancel=None, deadline=time.monotonic()+30)
    queued = extract(selected, **kwargs)
    result, job = run_claim(h, payload, extraction(text))
    resumed = extract(selected, **kwargs)
    assert resumed['run_id'] == queued['run_id'] == str(job['run_id'])
    assert resumed['status'] == 'succeeded'
    assert len(resumed['claim_ids']) == 1
    assert len(h['calls']) == 1
    assert h['db'].execute('SELECT quote_exact FROM fact.claim WHERE id=%s', (resumed['claim_ids'][0],)).fetchone()[0] == text


def test_real_job_without_budget_is_held(harness):
    from tests.engine.N.test_publication import publish_html, request
    published, _, _ = publish_html(harness)
    payload = request(harness, published)
    harness['jobs'].submit('doc.claim_extract@1', payload, 'scheduled', context=harness['context'])
    harness['jobs'].budget = None
    assert harness['jobs'].claim('PR-no-budget', lanes=['model'], queue_keys=['batch.doc.claim_extract']) is None
    assert not harness['calls']
