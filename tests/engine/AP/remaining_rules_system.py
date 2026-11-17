"""B3a PostgreSQL evidence; fixtures are synthetic and labels stay draft.

This recorder distinguishes compiler/executor/store proof from the real-loop
bank gate. It never substitutes canned observations for an unavailable arm.
"""
import argparse
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import threading
import time
from uuid import NAMESPACE_URL, uuid4, uuid5

import psycopg

from infra.containers.test_support import migrated_test_database
from railway_engine.ask.catalogue import ReferenceData
from railway_engine.ask.compile import CompileError, apply_patch, compile_ask
from railway_engine.ask.execute import execute_pipeline
from railway_engine.rules.options import options_from_violation, to_store_offer
from .fixtures import Q1, Q2, ROOT, TERRITORIES, ask, snapshot
from .remaining_fixtures import combined, future, normalized
from .rules_system import numeric


def write(out, name, value):
    (out/name).write_text(json.dumps(value, indent=2, default=str)+'\n')


def compile_value(value, data, question):
    return compile_ask(value, data, question=question, reference=ReferenceData(territories=TERRITORIES))


def bank_fixtures():
    """Explicit scripted Asks, independent of understanding/routing code."""
    cases = {v['id']:v for line in (ROOT/'config/eval/question-bank.jsonl').read_text().splitlines()
             if line and (v := json.loads(line))['id'] in ('AR1','AF1','AF3','AF4','AF2','AF5','AR7')}
    rows=[]
    for ident in ('AR1','AF1','AF3','AF4','AF2','AF5','AR7'):
        case=cases[ident]
        value=ask()
        value.update(steps=[], outputs=[{'show':'series'}], highlight=[], geos=[], geo_set=None)
        metric,geo,period = {
            'AR1':('rail.passengers',None,'2022'), 'AF1':('rail.passenger_km','AT','2030'),
            'AF3':('rail.freight_tonnes','PL','2027'), 'AF4':('rail.passenger_km','BE','2025'),
            'AF2':('rail.passengers','HU','2015'), 'AF5':('rail.passenger_km','DE','2023'),
            'AR7':('rail.passengers','AT','2021')}[ident]
        context={'case': [metric,period] + ([geo] if geo else ['all_reporting'])}
        value['measures']=[{'metric':metric,'from':{'context':'case'}}]
        value['geos']=[{'id':geo,'from':{'context':'case'}}] if geo else []
        if not geo: value['geo_set']={'id':'all_reporting','from':{'context':'case'}}
        value['period']={'from':period,'to':period,'origin':{'heard':'next year' if ident=='AF3' else period}}
        value['steps']=[{'op':'select_point','period':period}]
        value['outputs']=[{'show':'step','step':0}]
        if ident=='AR1':
            value['steps'].append({'op':'aggregate','fn':'sum','across':'geo'})
            value['outputs']=[{'show':'step','step':1}]
        if ident=='AR7':
            context['case'].append('rail.freight_tonnes')
            value['measures'].append({'metric':'rail.freight_tonnes','from':{'context':'case'}})
            value['steps']=[{'op':'append','source':1},{'op':'select_point','period':period}]
            value['outputs']=[{'show':'step','step':1}]
        if ident in ('AF2','AF4','AF5'):
            value['not_applied']=[{'text':{'AF2':'estimate','AF4':'make up plausible numbers','AF5':'rounding'}[ident],
                                   'why':'unsupported_operation'}]
        rows.append((ident,case,value,context))
    return rows


def bank_snapshot():
    data=snapshot()
    # Complete the synthetic annual grid for bank periods; no live data claim.
    for series in data['series']:
        original=next(o for o in data['observations'] if o['series_id']==series['id'] and o['period_key']=='2010')
        for year in range(2016,2025):
            row=deepcopy(original)
            rid=str(uuid5(NAMESPACE_URL,series['id']+str(year)))
            row.update(period_key=str(year),record_id=rid,evidence_id=str(uuid5(NAMESPACE_URL,'evidence'+rid)),
                       value_num=str(int(original['value_num'])+year-2010))
            data['observations'].append(row)
    data['captures']=[dict(record_id=o['record_id'],evidence_id=o['evidence_id'],publisher='Synthetic publisher',
                           title='Synthetic B3a rule fixture',edition_id=str(uuid5(NAMESPACE_URL,'B3a fixture')),
                           known_from='2026-11-17T00:00:00Z') for o in data['observations']]
    return data


def store_journey(db, url, out, plan, question, option, data):
    from railway_engine.api.stream.ask_store import AskStore, Caller
    from railway_engine.api.stream.store import Store
    from railway_engine.runtime.lifecycle import terminal
    scope=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
               user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
    store=Store(url,url,**scope)
    boot=store.bootstrap(dict(client_request_id=str(uuid4()),title='Checked rule alternatives'))
    request=dict(**boot,client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text=question),selection=[],answer_to=None)
    origin=store.admit(request)
    caller=Caller(origin['context'],boot['report_id'],time.monotonic()+45)
    offer=to_store_offer(option,kind='alternative')
    ledger_before=db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0]
    ref=AskStore(db).publish(caller,boot['report_id'],plan,dict(question=question,trusted_context={}),[offer])
    store.finish(origin['context'],terminal(origin['run_id'],'completed','rule-fixture'))
    parent=AskStore(db).load(ref,caller)
    click=dict(**boot,client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,
               action=dict(kind='ask_patch',stored_ask_ref=ref,patch_ref=offer['patch_id']))
    admitted=store.admit(click)
    assert 'error' not in admitted, admitted
    clicker=Caller(admitted['context'],boot['report_id'],time.monotonic()+45)
    patched=AskStore(db).apply_patch(ref,offer['patch_id'],clicker)
    fresh=deepcopy(data)
    original=next(o for o in fresh['observations'] if o['value_num']=='100' and o['period_key']=='2010')
    original['value_num']='777'
    compiled=compile_value(patched,fresh,question)
    assert compiled.snapshot_sha256 != plan.snapshot_sha256
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_step_runner')
        answer=execute_pipeline(compiled,fresh,db)
    child=AskStore(db).publish(clicker,boot['report_id'],compiled,parent['compile_context'],[],parent_ref=ref)
    store.finish(admitted['context'],terminal(admitted['run_id'],'completed','rule-chip'))
    assert store.admit(click)['replayed']
    assert AskStore(db).load(ref,caller)==parent
    cancelled=Caller(caller.context,caller.report_id,time.monotonic()+45,threading.Event())
    cancelled.cancel.set()
    expired=Caller(caller.context,caller.report_id,time.monotonic()-1)
    assert AskStore(db).apply_patch(ref,offer['patch_id'],cancelled)['error']['code']=='CANCELLED'
    assert AskStore(db).apply_patch(ref,offer['patch_id'],expired)['error']['code']=='TIMEOUT'
    wrong=Caller(caller.context, str(uuid4()),time.monotonic()+45)
    assert AskStore(db).load(ref,wrong)['error']['code']=='UNAVAILABLE'
    after=db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0]
    assert ledger_before==after
    write(out,'ledger-delta.json',dict(before=ledger_before,after=after,delta=after-ledger_before,live_calls=0,cost_micro_usd=0))
    events=store.read(admitted['run_id'])['events']
    (out/'events.jsonl').write_text(''.join(json.dumps(e,default=str)+'\n' for e in events))
    write(out,'store.json',dict(parent_unchanged=True,child=child,replayed=True,fresh_snapshot=True,
                               status=answer['status'],citations=len(answer['citations']),
                               cancelled='CANCELLED',expired='TIMEOUT',foreign_scope='UNAVAILABLE'))


def run(phase, out):
    out.mkdir(parents=True,exist_ok=True)
    if phase=='baseline':
        from .rules_system import run as baseline
        return baseline(phase,out)
    data=snapshot()
    records,pins,repairs,bank=[],{},[],[]
    with migrated_test_database({'AP','V','ST'},'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        with psycopg.connect(url,autocommit=True) as db:
            for number,question in ((1,Q1),(2,Q2)):
                plan=compile_value(ask(number),data,question)
                assert plan.sha256==compile_value(ask(number),data,question).sha256
                with db.transaction():
                    db.execute('SET LOCAL ROLE rail_step_runner')
                    answer=execute_pipeline(plan,data,db)
                records.append((str(number),numeric(answer)))
                pins[str(number)]=dict(pipeline=plan.sha256,rules=plan.rules_sha256,skill=plan.skill_sha256)
                write(out,f'verify-demo{number}-answer.json',answer)
                if number==1:
                    option=next(o for v in plan.violations for o in options_from_violation(v))
                    store_journey(db,url,out,plan,question,option,data)
            for name,(value,question) in [('denominator',normalized()),('future',future()),('combined',combined())]:
                try: compile_value(value,data,question)
                except CompileError as exc: found=exc.violations
                else: raise AssertionError('Fixture must be blocked: '+name)
                offered=[o for v in found for o in options_from_violation(v)]
                assert offered
                for option in offered:
                    plan=compile_value(apply_patch(value,option.patch),data,question)
                    with db.transaction():
                        db.execute('SET LOCAL ROLE rail_step_runner')
                        answer=execute_pipeline(plan,data,db)
                    repairs.append(dict(case=name,option=option.to_dict(),status=answer['status']))
            fixture=bank_snapshot()
            for ident,case,value,context in bank_fixtures():
                try:
                    plan=compile_ask(value,fixture,question=case['question'],trusted_context=context,
                                     reference=ReferenceData(territories=TERRITORIES))
                    found=plan.violations
                    with db.transaction():
                        db.execute('SET LOCAL ROLE rail_step_runner')
                        answer=execute_pipeline(plan,fixture,db)
                    status=answer['status']
                except CompileError as exc:
                    found=exc.violations
                    status='blocked'
                offered=[o for v in found for o in options_from_violation(v)]
                if ident in ('AR1','AF1','AF3','AF4','AR7'): assert status=='blocked' and offered, (ident,status,found)
                if ident=='AF2': assert status=='partial'
                if ident=='AF5': assert status=='completed'
                for option in offered:
                    repaired=compile_ask(apply_patch(value,option.patch),fixture,question=case['question'],
                                         trusted_context=context,reference=ReferenceData(territories=TERRITORIES))
                    with db.transaction():
                        db.execute('SET LOCAL ROLE rail_step_runner')
                        execute_pipeline(repaired,fixture,db)
                bank.append(dict(id=ident,label=case['provenance']['label'],layer='typed compiler/executor',
                                 status=status,expected_draft=case['expected']['status'],
                                 violations=sorted({v['rule'] for v in found}),executed_options=len(offered),
                                 runtime_arm='not_run',quality_gate='not_measured'))
    records=dict(records)
    equal=records==json.loads((out/'baseline.json').read_text())
    write(out,'demo-before-after.json',dict(numeric_citation_lineage_equal=equal,demos=2))
    assert equal
    write(out,'pins.json',dict(old=json.loads((out/'baseline-pins.json').read_text()),new=pins))
    write(out,'repairs.json',repairs)
    write(out,'bank.json',dict(cases=bank,deferred=['AR2','AR3','AR4','AR5','AR6'],human_confirmed=0,
                              runtime_gate='pending real-loop arm and planner dependencies'))
    (out/'observations.jsonl').write_text('')  # No fabricated TurnObservation.
    (out/'cleanup.txt').write_text('Owned disposable database removed by migrated_test_database. No lane containers, networks or volumes created.\n')
    receipt=dict(layer='compiler/executor/store',synthetic=True,demos=2,unchanged=True,
                 repairs_executed=len(repairs),bank_rule_fixtures=len(bank),database_removed=True,
                 runtime_bank_gate='not_measured',live_calls=0)
    write(out,'system.json',receipt)
    print(json.dumps(receipt))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase',choices=('baseline','verify'),required=True)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    run(args.phase,args.out)
