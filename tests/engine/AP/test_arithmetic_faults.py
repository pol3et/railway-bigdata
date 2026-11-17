"""Arithmetic through real scoped ports: persistence, isolation and rollback."""
import asyncio
from dataclasses import replace
import time
from threading import Event
from uuid import uuid4

import pytest
from psycopg.pq import TransactionStatus

from tests.engine.TE.conftest import db, ctx
from railway_engine.ask.compile import CompileError
from railway_engine.db.serving import ServingStore
from railway_engine.runtime.loop.ports import TurnFailure
from railway_engine.widgets.versions.storage import load_source
from .test_statistics_ports import ports, request, QUESTION
from .test_arithmetic_compile import POLICY


@pytest.mark.parametrize('steps,grain', [
    ([{'op':'select_point','period':'2014'},{'op':'sort','field':'value','order':'asc'}],'cross_section'),
    ([{'op':'select_point','period':'2014'},{'op':'aggregate','fn':'median','across':'geo'}],'scalar'),
    ([{'op':'window','fn':'mean','size':2,'missing':'complete'}],'series'),
])
def test_arithmetic_reopen_preserves_shape_caveat_lineage_and_order(db,ctx,steps,grain):
    a=request(); a['steps']=steps; a['outputs']=[{'show':'step','step':len(steps)-1}]
    p=ports(db)
    frozen=asyncio.run(p.compile_statistics(ctx,a,question=QUESTION,trusted_context={},skill=POLICY))
    saved=asyncio.run(p.execute_statistics(ctx,frozen))
    again=asyncio.run(p.execute_statistics(ctx,frozen))
    assert [s['handle'] for s in saved.steps]==[s['handle'] for s in again.steps]
    reopened=load_source(ServingStore(db),ctx,saved.steps[-1]['handle'],'saved').source
    assert reopened.grain==grain
    assert reopened.table==saved.steps[-1]['table']
    assert reopened.cell_lineage==saved.steps[-1]['cell_lineage']
    shape=frozen.pipeline.step_shapes[-1]
    for name in ('frequency','series_key','row_key','value_field','metric_id','definition_id'):
        assert getattr(reopened,name)==getattr(shape,name)
    if grain=='scalar':
        assert reopened.series_key==['scope'] or reopened.series_key==('scope',)
        assert reopened.caveats and 'not a total' in reopened.caveats[0]
        from railway_engine.widgets.presets import compile_view
        from railway_engine.widgets.versions.storage import execution_from_source
        view=compile_view('table',execution_from_source(reopened),reopened,widget_id=str(uuid4()),version=1)
        assert any('not a total' in r['values'].get('_vw_text','') for r in view['render_tables']['annotations'])
    if steps[-1]['op']=='sort': assert reopened.ordered


def test_cancel_during_arithmetic_persistence_rolls_back_all_outputs(db,ctx,monkeypatch):
    a=request(); a['steps']=[{'op':'window','fn':'mean','size':2,'missing':'complete'}]; a['outputs']=[{'show':'step','step':0}]
    p=ports(db)
    frozen=asyncio.run(p.compile_statistics(ctx,a,question=QUESTION,trusted_context={},skill=POLICY))
    before=db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0]
    original=ServingStore.save_result
    def cancel_after(self,*args,**kw):
        result=original(self,*args,**kw)
        if args[1]['kind']=='analysis': p.cancel.set()
        return result
    monkeypatch.setattr(ServingStore,'save_result',cancel_after)
    with pytest.raises(TurnFailure): asyncio.run(p.execute_statistics(ctx,frozen))
    assert db.info.transaction_status==TransactionStatus.IDLE
    assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0]==before


def test_foreign_scope_stale_calculation_and_expired_turn_fail_closed(db,ctx):
    a=request(); a['steps']=[{'op':'sort','field':'value','order':'asc'}]; a['outputs']=[{'show':'step','step':0}]
    p=ports(db); frozen=asyncio.run(p.compile_statistics(ctx,a,question=QUESTION,trusted_context={},skill=POLICY))
    with pytest.raises(CompileError,match='PIPELINE|CALCULATIONS'):
        asyncio.run(p.execute_statistics(ctx,replace(frozen,pipeline=replace(frozen.pipeline,calculations_sha256='b'*64))))
    with pytest.raises(TurnFailure): asyncio.run(p.execute_statistics(ctx|{'conversation_id':str(uuid4())},frozen))
    p.deadline=time.monotonic()-1
    with pytest.raises(TurnFailure): asyncio.run(p.execute_statistics(ctx,frozen))
