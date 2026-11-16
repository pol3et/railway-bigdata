"""U10: bounded reset validates recipes before setup; never clears unknown history."""
import asyncio
import json
import pytest

def recipe():
    return dict(schema_version='railway-eval-state-v1',history=[],reset_recipe='fresh-conversation',widgets=[dict(alias='selected',version=1,state_json=json.dumps(dict(schema_version='railway-widget-seed-v1',query=dict(metric_id='rail.passenger_km',binding_id=None,geo=['HU','AT'],frequency='A',period_from='2010',period_to='2014',rollup_to=None,dim1=None,values1=[],dim2=None,values2=[],group_by=[],other_publishers='none',as_of=None),render=dict(preset='line',title=None))))])

@pytest.mark.parametrize('mutate',[lambda s:s.update(history=['previous']),lambda s:s['widgets'][0].update(version=2),lambda s:s['widgets'][0].update(state_json='{}'),lambda s:s.update(reset_recipe='clear-everything')])
def test_unsupported_reset_never_calls_store(mutate):
    from railway_engine.evaluation.checkpoint.reset import reset_state, ResetUnsupported
    state=recipe();mutate(state)
    with pytest.raises(ResetUnsupported):asyncio.run(reset_state(None,state,corpus={}))

def test_valid_seed_passes_only_validated_public_recipe():
    from railway_engine.evaluation.checkpoint.reset import reset_state
    calls=[]
    class Store:
        async def seed_widget(self,seed,corpus):
            calls.append(seed);return {'conversation_id':'new'}, {'widget_id':'id'}, 'id'
    context,selection,aliases=asyncio.run(reset_state(Store(),recipe(),corpus={}))
    assert context=={'conversation_id':'new'} and selection==[{'widget_id':'id'}]
    assert aliases=={'id':'selected'} and calls[0]['query']['geo']==['HU','AT']


def test_real_seed_restores_selected_widget_and_symbolic_parity(tmp_path,monkeypatch):
    import importlib.util
    from pathlib import Path
    from uuid import uuid4
    import psycopg
    from infra.containers.test_support import migrated_test_database
    from railway_engine.catalogue.reference import accept_reference
    from railway_engine.evaluation.checkpoint.runtime_adapter import EngineStore,seal_database
    from railway_engine.evaluation.checkpoint.reset import reset_state
    from railway_engine.evaluation.checkpoint.effects import normalise_effects
    from railway_engine.tools.workspace.service import WorkspaceTools
    from railway_engine.widgets.versions import WidgetVersions
    root=Path(__file__).resolve().parents[3]
    spec=importlib.util.spec_from_file_location('eh_catalogue_fixture',root/'db/tests/K/helpers.py')
    helpers=importlib.util.module_from_spec(spec);spec.loader.exec_module(helpers)
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        monkeypatch.setenv('RAIL_EVIDENCE_DATABASE_URL',url);monkeypatch.setenv('RAIL_WORKSPACE_DATABASE_URL',url)
        with psycopg.connect(url,autocommit=True) as db:
            helpers.publish_sources(db,tmp_path);accept_reference(db,**helpers.actor(db))
            actor=helpers.actor(db)
            ids=[str(r[0]) for r in db.execute('SELECT record_id FROM stats.observations_at(NULL,statement_timestamp(),statement_timestamp())').fetchall()]
            corpus=db.execute('SELECT eval.snapshot(%s::uuid[])',(ids,)).fetchone()[0]
            seal_database(db)
            projections=[]
            for _ in range(2):
                store=EngineStore(tmp_path,api_db=db,eval_db=db,evidence_db=db,actor_id=actor['actor_id'],workspace_id=actor['workspace_id'])
                store.suite={'corpus':corpus};store.entries={e['record_id']:e for e in corpus['entries']};store._row={'run_id':str(uuid4())}
                ctx,selection,aliases=asyncio.run(reset_state(store,recipe(),corpus=corpus))
                assert len(selection)==1 and selection[0]['version']==1
                full=WorkspaceTools(WidgetVersions(db)).read(ctx,selection[0]['widget_id'],1)
                assert full['ok']
                assert selection[0]['render_hash']==full['presentation']['render_hash']
                store._effect_context=ctx
                projections.append(normalise_effects([],store.start_snapshots,aliases=aliases,resolver=store))
                assert db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0]==0
            assert projections[0]==projections[1]
