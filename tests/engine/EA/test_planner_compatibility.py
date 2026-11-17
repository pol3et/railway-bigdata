"""New checkpoint runs name the actual planner treatment and bind real reports."""
import asyncio
from copy import deepcopy
from uuid import uuid4
import pytest
from railway_engine.review import digest
from railway_engine.evaluation.checkpoint import comparison_scope as scope


def historical_arms():
    historical=scope.load_json(scope.ROOT/'config/evaluation/comparison-scope-v2.json')
    assert digest(historical)=='0aa5bbcfbfad58c78571e097b19bc7be6f5ce20a71af1df3fe0ae022a4647650'
    return [dict(id=a,config={'comparison_scope':deepcopy(historical)}) for a in ('lexical','bounded','engine')]


def test_new_scope_names_shared_host_projection():
    actual=scope._canonical_scope()
    assert actual['revision']=='statistics-host-projection-v3'
    for arm in ('engine','bounded'):
        assert 'statistics_host_projection' in actual['route_checks']['statistics'][arm]
        assert 'statistics_finalizer' not in actual['route_checks']['statistics'][arm]


def test_historical_inventory_is_immutable_offline_and_refused_live():
    arms=historical_arms()
    assert scope.validate_scope(arms)['revision']=='statistics-finalizer-v2'
    with pytest.raises(ValueError,match='historical.*offline'):
        scope.require_live_scope(arms)


def test_legacy_live_rejected_before_database_or_admission():
    from railway_engine.evaluation.checkpoint.runtime_adapter import EngineStore
    class NoDB:
        def execute(self,*args,**kwargs):raise AssertionError('Historical live treatment must stop before DB access')
    store=EngineStore.__new__(EngineStore);store.evidence=NoDB()
    with pytest.raises(ValueError,match='historical.*offline'):
        store.prepare(dict(arms=historical_arms()),[])


def test_adapter_bootstraps_real_report_and_carries_it_to_request(db,ctx,tmp_path):
    from railway_engine.evaluation.checkpoint.runtime_adapter import EngineStore
    from railway_engine.api.stream.store import Store
    store=EngineStore(tmp_path/'checkpoint',api_db=db,eval_db=db,evidence_db=db,
        actor_id=ctx['user_id'],workspace_id=ctx['workspace_id'])
    store.suite={'corpus':{k:ctx[k] for k in ('source_asof','system_asof')}}
    row=dict(run_id=str(uuid4()),request_id=str(uuid4()));store._row=row
    current=asyncio.run(store.empty_conversation())
    live,request=store.start_run(current,row,'rail passenger kilometres AT 2010-2014')
    assert request['report_id']
    real=db.execute('SELECT report_id::text FROM conv.conversation WHERE id=%s',(live['conversation_id'],)).fetchone()[0]
    assert request['report_id']==real
    snapshot=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id']).snapshot(real)
    assert snapshot['conversation_id']==live['conversation_id']


from tests.engine.RL.conftest import db,ctx
