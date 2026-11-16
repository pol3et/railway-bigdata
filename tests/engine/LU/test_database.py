"""Isolated shared-server database checks; only public fixtures are published."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from uuid import uuid4
import pytest
import psycopg
from railway_engine.tools.evidence.snapshot import freeze, load
from railway_engine.tools.evidence.service import EvidenceTools
from railway_engine.runtime.routing.statistics import resolve_request, ScopeError
from railway_engine.runtime.loop.statistics_scope import bind_scope, check_results


def frozen(db,ctx,question='AT rail passenger kilometres 2014'):
    expires=(datetime.now(UTC)+timedelta(seconds=60)).isoformat()
    handle=freeze(db,ctx,expires_at=expires);manifest=load(db,ctx,handle)
    scope=bind_scope(resolve_request(question,candidates=manifest['catalogue']),manifest=manifest,manifest_handle=handle)
    tool=EvidenceTools(db,manifest_handle=handle,expires_at=expires)
    args=dict(metric_id=scope.metric_id,binding_id=scope.binding_id,geo=list(scope.geos),frequency=scope.frequency,
        period_from=scope.period_from,period_to=scope.period_to,rollup_to=None,dim1=None,values1=[],dim2=None,values2=[],group_by=['geo'],other_publishers='none',as_of=None)
    result=tool.call('stats_query',args,ctx|{'idempotency_key':str(uuid4())});assert result['ok'],result
    return scope,tool.result(ctx,result['handle']),manifest,tool,args


def test_database_bound_native_and_named_publisher(db,ctx,runtime_db):
    scope,result,manifest,tool,args=frozen(runtime_db,ctx,'AT rail passenger kilometres 2014 Eurostat')
    assert scope.recipe=='lookup' and scope.period_from==scope.period_to=='2014'
    assert check_results(scope,result,None).status=='completed'
    assert len(result['data'])==1 and result['data'][0]['values']['value']=='11981'
    assert result['render_tables']['manifest_handle']==scope.manifest_handle
    assert result['render_tables']['captures'][0]['reading_id']
    missing=deepcopy(manifest);missing['catalogue']['bindings']=[]
    with pytest.raises(ScopeError) as error:
        bind_scope(scope,manifest=missing,manifest_handle=scope.manifest_handle)
    assert error.value.code=='NO_EVIDENCE'


@pytest.mark.parametrize('question,reason',[('HU rail passenger kilometres 2023','suppressed'),('AT rail passenger kilometres 1900','outside_span')])
def test_database_missing_preserved(db,ctx,runtime_db,question,reason):
    scope,result,*_=frozen(runtime_db,ctx,question)
    assert result['data'][0]['cells']['value']['missing_reason']==reason
    assert check_results(scope,result,None).finish_reason=='LOOKUP_'+reason.upper()


def test_database_foreign_and_reader_writes(db,ctx,runtime_db):
    scope,result,manifest,tool,args=frozen(runtime_db,ctx)
    foreign=ctx|{'task_id':str(uuid4()),'idempotency_key':str(uuid4())}
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        tool.call('stats_query',args,foreign)
    foreign=ctx|{'workspace_id':str(uuid4()),'idempotency_key':str(uuid4())}
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        tool.call('stats_query',args,foreign)
    db.execute('SET ROLE rail_result_reader')
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute('DELETE FROM serve.derived_result WHERE false')
    finally:db.execute('RESET ROLE')


def test_database_frozen_source_survives_publication(db,ctx,runtime_db,tmp_path):
    # Re-publish existing public fixture bytes with a new reading version; old handle stays exact.
    from railway_engine.acquisition.stats import parse_bytes,publish_batch
    scope,result,manifest,tool,args=frozen(runtime_db,ctx)
    original=deepcopy(result)
    from tests.engine.TE.conftest import ROOT
    content=(ROOT/'tests/fixtures/K/rail_pa_total.csv').read_bytes().replace(b',AT,2014,11981,',b',AT,2014,11982,')
    source=db.execute("SELECT id FROM raw.source WHERE source_key='eurostat-statistics'").fetchone()[0]
    from railway_engine.storage import Storage
    from io import BytesIO
    marker=tmp_path/'README.md';marker.write_text('Disposable lookup fixture')
    storage=Storage(tmp_path/'raw',db,mount_marker=marker)
    artifact=storage.put(BytesIO(content),dict(source_id=str(source),artifact_class='publisher_response',durability='original',retention_class='original',run_id=None,media_type='text/csv'))
    fetch=db.execute("INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha) VALUES(%s,'rail_pa_total','https://example.invalid/synthetic-lookup-revision','{}','manual','http','new_bytes',%s) RETURNING id",(source,artifact['sha256'])).fetchone()[0]
    from railway_engine.documents.publication.lineage import register_capture_inputs
    from railway_engine.acquisition.stats.parser import VERSION
    batch=parse_bytes(content,'rail_pa_total')
    pin=register_capture_inputs(db,storage,source_id=source,sha=artifact['sha256'],
        processor_key='acq.stats_parse@1',processor_version=VERSION,code_path=__file__,
        settings=dict(fixture='LU lookup revision',dataset=batch.dataset,config_digest=batch.config_digest))
    publish_batch(db,batch,source_id=source,fetch_id=fetch,input_manifest_sha=pin)
    assert db.execute("SELECT count(*) FROM stats.observation WHERE value_num=11982").fetchone()[0]>0
    assert tool.result(ctx,result['handle'])==original
    assert load(db,ctx,scope.manifest_handle)==manifest


def test_database_evaluation_native_reference(db,ctx,runtime_db):
    import json
    from railway_engine.evaluation.checkpoint.runtime_adapter import EngineStore
    from railway_engine.db.serving import ServingStore
    scope,result,manifest,tool,args=frozen(runtime_db,ctx)
    row=result['data'][0]
    adapter=object.__new__(EngineStore)
    adapter.serving=ServingStore(runtime_db)
    adapter.entries={o['record_id']:dict(content=json.dumps(o),evidence_id=o['evidence_id']) for o in manifest['observations']}
    value=adapter.value(ctx,dict(handle=result['handle'],row_id=row['row_id'],column='value'))
    assert value['value']=='11981' and value['period']=='2014' and value['unit']=='MIO_PKM'
    assert value['subject_id'] and value['measure_id']==scope.metric_id and value['provenance']
