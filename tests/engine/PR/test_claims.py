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
    monkeypatch.setattr(claims, 'load_inputs', lambda *a, **kw: dict(
        artifact_sha=selection['source_sha256'], source_id=selection['source_id'],
        edition_id=selection['edition_id'], blocks=[dict(text='🚆 '+selection['quote']['text'])]))
    monkeypatch.setattr(claims, 'submit_once', lambda jobs, payload, **kw:
        jobs.submit('doc.claim_extract@1', payload, 'scheduled', context=kw['context']))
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


def test_live_claim_profile_matches_qualification_effort_and_caps():
    from railway_engine.documents.news.service import configured_profile
    from railway_engine.models.composition import resolve_profile, profile_identity, identity_sha256
    from railway_engine.models.qualification import qualify
    from railway_engine.models.settings import ModelUnavailable
    env = dict(RAIL_MODEL_PROFILE='hosted', RAIL_HOSTED_API_KEY='synthetic-no-call',
               RAIL_MODEL_BUDGET_SCOPE='b-project-real', RAIL_MODEL_SCOPE_CAP_MICRO_USD='500000',
               RAIL_MODEL_RUN_CAP_MICRO_USD='500000')
    profile = resolve_profile(env)
    record = qualify(profile, None)
    record['outcomes'].update(named_tool_choice=True, forced_final=True, forced_route=True, usage_fields=True)
    record['qualified_at'] = '2026-11-17T00:00:00Z'
    configured = configured_profile({'profile':'hosted', 'qualification_sha':'a'*64}, record, {'model':'gpt-6-luna'}, env)
    assert configured.reasoning_effort == 'low'
    assert configured.capability_record_sha == 'a'*64
    with pytest.raises(ModelUnavailable):
        configured_profile({'profile':'hosted', 'qualification_sha':'a'*64}, record,
                           {'model':'gpt-6-luna'}, env | {'RAIL_HOSTED_REASONING_EFFORT':'high'})
    with pytest.raises(ModelUnavailable):
        configured_profile({'profile':'hosted', 'qualification_sha':'a'*64}, record,
                           {'model':'gpt-6-luna'}, env | {'RAIL_MODEL_SCOPE_CAP_MICRO_USD':'500001'})


def test_complete_passage_request_retains_normal_quote_checks(harness):
    from railway_engine.documents.news.extractor import ClaimExtractor
    from tests.engine.N.test_checks import block, extraction
    text = 'Die Strecke soll im Dezember 2025 öffnen. Die Kosten sind geplant.'
    harness['replies'].append({'extractions':[extraction(text.replace('2025', '2026'))]})
    result = ClaimExtractor(harness['gateway'], prompt_version='synthetic-complete/1', complete_passage=True).extract(
        [block(text)], metadata={'publisher':'Synthetic audit'}, run_ref={'kind':'job','run_id':harness['run_id'],'step':'complete'})
    assert result['checks'][0]['verification'] == 'rejected'
    assert 'complete supplied passage' in harness['calls'][0]['messages'][0]['content']


def test_real_gateway_scripted_claim_and_durable_resume(harness, selection):
    from railway_engine.project_real.claims import extract
    from tests.engine.N.test_publication import publish_html, request, run_claim
    from tests.engine.N.test_checks import extraction
    h = harness
    published, handoff, edition = publish_html(h)
    payload = request(h, published)
    text = h['db'].execute('SELECT text FROM doc.passage WHERE id=%s', (payload['passage_ids'][0],)).fetchone()[0]
    selected = selection | dict(source_id=h['source'], edition_id=edition, reading_id=published['parse_run_id'], passage_id=payload['passage_ids'][0],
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
    provenance = h['db'].execute('SELECT s.qualifiers FROM fact.claim c JOIN fact.statement s ON s.id=c.statement_id WHERE c.id=%s',
                                 (resumed['claim_ids'][0],)).fetchone()[0]
    assert provenance['source_page'] == {'status':'accepted', 'escalations':[]}


def test_claim_inputs_preserve_page_caveat(db, published_pdf):
    from railway_engine.documents.news.service import claim_payload, load_inputs
    f = published_pdf; selected = f['selection']
    context = {'workspace_id':f['workspace'], 'user_id':f['owner']}
    payload = claim_payload(db, f['storage'], selected['reading_id'], [selected['passage_id']],
                            model='synthetic', prompt_version='PR/1', actor_context=context)
    inputs = load_inputs(db, f['storage'], payload, actor_context=context)
    assert inputs['blocks'][0]['page_status'] == 'needs_review'
    assert inputs['blocks'][0]['page_escalations'] == ['quote_not_unique_or_mismatched']


def test_unknown_model_block_stays_rejected_without_page_provenance(harness):
    from tests.engine.N.test_publication import publish_html, request, run_claim
    from tests.engine.N.test_checks import extraction
    published, _, _ = publish_html(harness)
    payload = request(harness, published)
    result, _ = run_claim(harness, payload, extraction('Synthetic text', block_id='invented'))
    assert result['counters']['rejected'] == 1
    assert result['output_ids'] == []


def test_real_job_without_budget_is_held(harness):
    from tests.engine.N.test_publication import publish_html, request
    published, _, _ = publish_html(harness)
    payload = request(harness, published)
    harness['jobs'].submit('doc.claim_extract@1', payload, 'scheduled', context=harness['context'])
    harness['jobs'].budget = None
    assert harness['jobs'].claim('PR-no-budget', lanes=['model'], queue_keys=['batch.doc.claim_extract']) is None
    assert not harness['calls']


def source_selection(harness, selection):
    from tests.engine.N.test_publication import publish_html, request
    published, handoff, edition = publish_html(harness)
    payload = request(harness, published)
    doc, text = harness['db'].execute('SELECT document_id,text FROM doc.passage WHERE id=%s', (payload['passage_ids'][0],)).fetchone()
    return selection | dict(document_id=str(doc), edition_id=edition, source_id=harness['source'],
        reading_id=published['parse_run_id'], passage_id=payload['passage_ids'][0],
        source_sha256=handoff['artifact_sha256'], quote=dict(text=text,start=0,end=len(text)))


@pytest.mark.parametrize('field', ['source_sha256', 'quote'])
def test_stale_source_or_quote_cannot_enqueue(harness, selection, field):
    from railway_engine.project_real.claims import extract
    selected = source_selection(harness, selection)
    if field == 'source_sha256': selected[field] = 'f'*64
    else: selected['quote'] = dict(text='Changed text',start=0,end=12)
    before = harness['db'].execute('SELECT count(*) FROM ops.run').fetchone()[0]
    with pytest.raises(ValueError):
        extract(selected, jobs=harness['jobs'], reader=harness['db'], storage=harness['storage'],
                context=harness['context'], model='synthetic', prompt_version='N-test/1',
                cancel=None, deadline=time.monotonic()+30)
    assert harness['db'].execute('SELECT count(*) FROM ops.run').fetchone()[0] == before
    assert not harness['calls']


def test_cancelled_preparation_never_requeues(harness, selection):
    from railway_engine.project_real.claims import extract
    selected = source_selection(harness, selection)
    kw = dict(jobs=harness['jobs'], reader=harness['db'], storage=harness['storage'],
              context=harness['context'], model='synthetic', prompt_version='N-test/1',
              cancel=None, deadline=time.monotonic()+30)
    first = extract(selected, **kw)
    harness['jobs'].cancel(UUID(first['run_id']), context=harness['context'])
    second = extract(selected, **kw)
    assert second['run_id'] == first['run_id'] and second['status'] == 'cancelled'
    assert not harness['calls']
