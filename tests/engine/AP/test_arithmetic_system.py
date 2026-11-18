"""Frozen published fixtures -> wire -> compile -> execute -> persist -> reopen."""
import asyncio
from copy import deepcopy
from fractions import Fraction
import importlib.util
import json
import os
from pathlib import Path
import time
from uuid import uuid4

import pytest

from tests.engine.TE.conftest import db, ctx
from railway_engine.ask.compile import CompileError, apply_patch
from railway_engine.ask.wire import encode_ask, decode_plan_call
from railway_engine.db.serving import ServingStore
from railway_engine.rules.options import options_from_violation
from railway_engine.widgets.versions.storage import load_source
from .arithmetic_fixtures import publish_arithmetic_cells, scripted_bank_asks
from .fixtures import Q1, Q2, ROOT, ask
from .test_statistics_ports import ports
from .test_arithmetic_compile import POLICY, annual_quarterly_ask


def new_context(db,base):
    """Each question owns a separate task manifest and production run scope."""
    context=base|dict(conversation_id=None,agent_run_id=None,task_id=str(uuid4()),turn_id=None,
                      tool_call_id=None,idempotency_key=str(uuid4()))
    context['turn_id']=context['task_id']
    store=ServingStore(db)
    context['conversation_id']=str(store.create_conversation(context,'Synthetic arithmetic system case'))
    message=store.append_user_message(context,dict(role='user',parts=[],client_request_id=str(uuid4())))
    run=store.start_run(context,dict(trigger_message_id=message['id'],client_request_id=str(uuid4()),
        model_profile='synthetic',prompt_profile='evidence',budget_profile='standard',
        prompt_manifest_version='1',runtime_version='test'))
    context['agent_run_id']=run['id']
    call=store.record_tool_call(context,dict(seq=1,attempt_no=1,mcp_server='rail-evidence',tool_name='snapshot',
        contract_version='1',args={},allowed=True,status='ok'))
    context['tool_call_id']=call['id']
    return context


def test_production_scoped_arithmetic_system(db,ctx):
    fixture=publish_arithmetic_cells(db)
    stamp=db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat().replace('+00:00','Z')
    ctx=ctx|{'source_asof':stamp,'system_asof':stamp}
    p=ports(db); p.deadline=time.monotonic()+180
    cases=[]
    for number,question in ((1,Q1),(2,Q2)): cases.append((f'demo{number}',ask(number),question,{}))
    folder=ROOT/'config/skills/statistics'
    for name in ('growth-top5','country-gap','ratio','published-share','cagr','trailing-window','quarterly-rollup','filter-sort','unweighted-statistic'):
        card=json.loads((folder/'recipes'/f'{name}.yaml').read_text())
        cases.append((name,json.loads((folder/card['asks'][0]).read_text()),card['question'],card['trusted_context']))
    asks={}; pipelines={}; results={}; citations={}; reopen={}; oracles={}; pins={}
    before=db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0]
    base_context=ctx
    for name,value,question,context in cases:
        ctx=new_context(db,base_context); p=ports(db); p.deadline=time.monotonic()+180
        value=decode_plan_call('submit_plan',dict(ask=encode_ask(value),patch=None,base_ref=None))['ask']
        frozen=asyncio.run(p.compile_statistics(ctx,value,question=question,trusted_context=context,skill=POLICY))
        stored=asyncio.run(p.execute_statistics(ctx,frozen))
        again=asyncio.run(p.execute_statistics(ctx,frozen))
        assert [r['handle'] for r in stored.steps]==[r['handle'] for r in again.steps]
        opened=[load_source(ServingStore(db),ctx,r['handle'],'reopen').source for r in stored.steps]
        for i,source in enumerate(opened):
            assert source.table==stored.steps[i]['table']
            assert source.cell_lineage==stored.steps[i]['cell_lineage']
            assert source.frequency==frozen.pipeline.step_shapes[i].frequency
        if name=='growth-top5': assert len(stored.steps[-1]['table'])==5
        if name=='quarterly-rollup': assert opened[-1].frequency=='A' and opened[-1].caveats
        if name=='country-gap': assert all(r['cells']['value']['value']=='100' for r in stored.steps[-1]['table'])
        if name in ('country-gap','ratio','published-share'):
            plan=frozen.pipeline; left_source=stored.sources[0]['table']
            right_source=stored.references[0]['table'] if name=='published-share' else left_source
            lhs=next(r for r in left_source if r['values']['geo']=='HU' and r['values']['period']==plan.period_from)
            rhs=next(r for r in right_source if r['values']['geo']==('EU27_2020' if name=='published-share' else 'AT') and r['values']['period']==plan.period_from)
            left,right=Fraction(lhs['values']['value']),Fraction(rhs['values']['value'])
            expected=left-right if name=='country-gap' else left/right*(100 if name=='published-share' else 1)
            actual=Fraction(stored.steps[-1]['table'][0]['cells']['value']['value'])
            assert abs(actual-expected)<=Fraction(1,10**12)
            oracles[name]={'expected_rational':str(expected),'actual':str(actual)}
        asks[name]=value; pipelines[name]=frozen.pipeline.to_dict(); results[name]=stored.answer
        citations[name]=stored.citations
        reopen[name]=dict(handles=[r['handle'] for r in stored.steps],unchanged=True,
                          shapes=[dict(grain=s.grain,frequency=s.frequency,ordered=s.ordered,caveats=s.caveats) for s in opened])
        pins[name]=dict(snapshot=frozen.pipeline.snapshot_sha256,rules=frozen.pipeline.rules_sha256,
                        skill=frozen.pipeline.skill_sha256,calculations=frozen.pipeline.calculations_sha256)
    # A prohibited total yields value-checked alternatives, including the new median.
    value=ask(2); value['steps']=[{'op':'aggregate','fn':'sum','across':'geo'}]; value['outputs']=[{'show':'step','step':0}]
    with pytest.raises(CompileError) as caught:
        asyncio.run(p.compile_statistics(ctx,value,question=Q2,trusted_context={},skill=POLICY))
    options=[o for v in caught.value.violations for o in options_from_violation(v)]
    assert options and any(o.generator=='median_across' for o in options)
    repaired=[]
    for option in options:
        ctx=new_context(db,base_context); p=ports(db)
        frozen=asyncio.run(p.compile_statistics(ctx,apply_patch(value,option.patch),question=Q2,trusted_context={},skill=POLICY))
        stored=asyncio.run(p.execute_statistics(ctx,frozen))
        assert stored.answer['claims']
        repaired.append(option.to_dict())
    bank=[]
    for ident,case,value,context in scripted_bank_asks():
        ctx=new_context(db,base_context); p=ports(db)
        found=[]; stored=None
        try:
            frozen=asyncio.run(p.compile_statistics(ctx,value,question=case['question'],trusted_context=context,skill=POLICY))
            stored=asyncio.run(p.execute_statistics(ctx,frozen)); status=stored.answer['status']
            found=stored.answer['violations']
        except CompileError as exc: found=exc.violations; status='blocked'
        offered=[o for v in found for o in options_from_violation(v)]
        if ident in ('AR1','AR5','AR7','AF1','AF3','AF4'): assert status=='blocked' and offered,(ident,status)
        elif ident=='AF2': assert status=='partial'
        else: assert status=='completed',(ident,status)
        bank.append(dict(id=ident,label=case['provenance']['label'],confirmed=False,mode='scripted Ask through production ports',
            status=status,compiled_alternatives=len(offered),rules=[v['rule'] for v in found],
            expected_label_measured=False,interface_conflict=ident=='AR5',pre_A5_alternative=ident=='AR4'))
    after=db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0]
    assert before==after
    out=os.environ.get('RAIL_ARITH_SYSTEM_OUT')
    if out:
        folder=Path(out); folder.mkdir(parents=True,exist_ok=True)
        # The planner owns real-loop observations. These direct scoped-port
        # calls do not produce one, regardless of planner availability.
        (folder/'observations.jsonl').write_text('')
        for name,value in {'fixture':fixture,'asks':asks,'pipelines':pipelines,'results':results,'citations':citations,'bank':bank,
                           'reopen':reopen,'independent-oracles':oracles,'pins':pins,'repairs':repaired,
                           'ledger-delta':dict(before=before,after=after,live_calls=0,cost_micro_usd=0),
                           'system':dict(production_ports_passed=True,real_loop_bank_measured=False,
                                         runtime_arm_available=importlib.util.find_spec('railway_engine.evaluation.agentic.adapter') is not None,
                                         reason='This driver exercises scoped ports directly; scripted planner evidence is recorded separately.'),
                           'cleanup':dict(database=db.info.dbname,managed_by='migrated_test_database finally')}.items():
            (folder/(name+'.json')).write_text(json.dumps(value,indent=2,default=str)+'\n')
