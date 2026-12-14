import threading
import time
import pytest
from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator


def test_search_all_identities_are_addressable(search_args, hit):
    from railway_engine.tools.evidence.documents import search_envelope, facts, validate_arguments
    validate_arguments('docs_search', search_args)
    data=dict(hits=[hit],documents_considered=1,fetch_candidates=[],keyword_engine='builtin')
    result=search_envelope('h_search','2026-11-16T00:00:00Z',data)
    validator('schema/result.schema.json').validate(result)
    assert result['handle_kind']=='passage_set' and result['preview_count']==result['row_count']==1
    addresses=facts(dict(handle='h_search',kind='search_hits',data=[hit]))
    assert addresses['rows'][0]['row_id']==hit['passage_id']
    assert addresses['rows'][0]['keys']['document_id']==hit['document_id']
    assert addresses['rows'][0]['role']=='passage'
    assert any('builtin' in x for x in result['limitations'])


def test_read_returns_tf_window_and_handle_unchanged(window):
    from railway_engine.tools.evidence.documents import read_envelope, facts
    result=read_envelope(dict(handle='h_read',window=window),'2026-11-16T00:00:00Z')
    validator('schema/result.schema.json').validate(result)
    assert result['data']==window and result['handle']=='h_read' and result['handle_kind']=='passage'
    assert facts(dict(handle='h_read',kind='passage_window',data=[window]))['rows'][0]['keys']['start']==0


@pytest.mark.parametrize('key,value', [('limit',9),('cursor','next'),('project_id','00000000-0000-4000-8000-000000000001'),('doc_type','announcement'),('query','  '),('as_of','2020-01-01'),('query','x'*241)])
def test_unsupported_controls_refuse_before_reads(search_args,key,value):
    from railway_engine.tools.evidence.documents import validate_arguments
    search_args[key]=value
    with pytest.raises(CalculationError): validate_arguments('docs_search',search_args)


def test_oversized_projection_refuses_without_truncation(hit):
    from railway_engine.tools.evidence.documents import search_envelope, facts
    with pytest.raises(CalculationError):
        search_envelope('h','2026-11-16T00:00:00Z',dict(hits=[hit]*9,documents_considered=1,fetch_candidates=[],keyword_engine='builtin'))
    with pytest.raises(CalculationError): facts(dict(handle='h',kind='search_hits',data=[dict(hit,title='x'*1_000_001)]))


def test_empty_results_honest_coverage():
    from railway_engine.tools.evidence.documents import search_envelope
    result=search_envelope('h','2026-11-16T00:00:00Z',dict(hits=[],documents_considered=0,fetch_candidates=[],keyword_engine='builtin'))
    assert result['row_count']==0 and any('load' in s.lower() for s in result['limitations'])


def test_embedding_process_reused_and_closed():
    from railway_engine.tools.evidence.embedding_worker import BoundedEmbedder
    with BoundedEmbedder('.',deadline=time.monotonic()+10,cancel=threading.Event(),factory=FixedEncoder) as encoder:
        assert len(encoder.encode(['cost'])[0])==1024
        process=encoder.process
        assert encoder.encode(['Kosten'])[0][0]==1 and encoder.process is process
    assert not process.is_alive()


@pytest.mark.parametrize('cancelled',[False,True])
def test_embedding_timeout_kills_process(cancelled):
    from railway_engine.tools.evidence.embedding_worker import BoundedEmbedder, EmbeddingUnavailable
    cancel=threading.Event()
    if cancelled: cancel.set()
    start=time.monotonic()
    with BoundedEmbedder('.',deadline=start+.3,cancel=cancel,factory=SlowEncoder) as encoder:
        with pytest.raises(EmbeddingUnavailable): encoder.encode(['cost'])
        assert encoder.unavailable and (encoder.process is None or not encoder.process.is_alive())
    assert time.monotonic()-start<3


class FixedEncoder:
    def __init__(self, root): pass
    def encode(self, texts): return [[1.] + [0.] * 1023 for _ in texts]


class SlowEncoder:
    def __init__(self, root): pass
    def encode(self, texts):
        time.sleep(30)
        return [[1.] + [0.] * 1023 for _ in texts]


class FailedEncoder:
    def __init__(self, root): raise RuntimeError('private model path')


def test_failed_embedding_stays_a_sanitized_fallback():
    from railway_engine.tools.evidence.embedding_worker import BoundedEmbedder, EmbeddingUnavailable
    with BoundedEmbedder('.',deadline=time.monotonic()+10,cancel=threading.Event(),factory=FailedEncoder) as encoder:
        for _ in range(2):
            with pytest.raises(EmbeddingUnavailable,match='keyword fallback'): encoder.encode(['cost'])
        assert encoder.unavailable and not encoder.process.is_alive()


def test_query_pool_reuses_process_with_separate_caller_bounds():
    from railway_engine.tools.evidence.embedding_worker import QueryPool
    pool=QueryPool('.',factory=FixedEncoder)
    try:
        a=pool.query('Kosten',deadline=time.monotonic()+10,cancel=threading.Event())
        pid=pool.encoder.process.pid
        b=pool.query('cost',deadline=time.monotonic()+10,cancel=threading.Event())
        assert a==b and pool.encoder.process.pid==pid
        stopped=threading.Event();stopped.set()
        assert pool.query('never',deadline=time.monotonic()+10,cancel=stopped) is None
    finally:pool.close()


def test_search_schema_does_not_advertise_unreadable_preview_sizes(search_args):
    from railway_engine.tools.evidence.documents import validate_arguments
    schema = validator('tools/docs_search.model.schema.json')
    for limit in range(1, 21):
        args = dict(search_args, limit=limit)
        if schema.is_valid(args):
            validate_arguments('docs_search', args)
