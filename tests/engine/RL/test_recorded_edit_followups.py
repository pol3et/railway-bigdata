"""QA run 3 follow-ups: scripted understanding, real saved charts and mutations."""
import asyncio
import json
from pathlib import Path
import time
from uuid import uuid4

import pytest
import psycopg

from railway_engine.api.stream.store import Store
from railway_engine.runtime.loop.ports import Ports
from railway_engine.runtime.loop.service import Loop
from railway_engine.tools.evidence.service import EvidenceTools
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions
from tests.engine.BE.live_fixture import saved_widget, request, query_args
from tests.engine.W.helpers import rescale
from .routing_support import routed_ports
from .recorded_cells import publish_recorded_cells
from tests.engine.ES.fixtures import accept_proposal

RECORDED = json.loads((Path(__file__).parents[2]/'fixtures/fix-followup/recorded.json').read_text())


async def run_edit(db, store, message, plan, selected, *, cancelled=False):
    ctx = store.admit(message)['context']
    ports = EditPorts(db, plan, selected, cancelled=cancelled)
    routed_ports(ports, 'widget-edit')
    events = [e async for e in Loop(ports).run(ctx['workspace_id'],ctx['conversation_id'],message,
        context=ctx,cancel=ports.cancel,deadline=ports.deadline)]
    for event in events[:-1]:
        store.append(ctx,event)
    store.finish(ctx,events[-1])
    return ports, events, ctx


def operation(kind, **values):
    return dict(kind=kind, base_period=None, scale=None, geo=None, status=None) | values


INDEX = operation('index', base_period='2010', scale='100')
CASES = [
    ('QA053t2', 'Make both lines start at 100 in 2010.', [INDEX], 'awaiting_approval'),
    ('QA054t2', 'Index both to 2010 = 100.', [INDEX], 'awaiting_approval'),
    ('QA055t2', 'Index both to 2010 = 100.', [INDEX], 'awaiting_approval'),
    ('QA059t3', 'Now show only 2014 in this one.', [operation('filter_period')], 'refused'),
    ('QA060t2', 'I meant passenger-kilometres, not passenger counts; keep the countries and dates.',
        [operation('swap_measure')], 'refused'),
    ('QA062t2', 'Index both to 2010 and add the EU average.', [INDEX, operation('append')], 'awaiting_approval'),
    ('QA062t3', 'Use the published EU-27 total, also indexed to 2010.',
        [INDEX, operation('append', geo='EU27_2020')], 'awaiting_approval'),
]


class EditPorts(Ports):
    def __init__(self, db, plan, selected, *, cancelled=False):
        super().__init__(db, db, db, None, evidence_url='', workspace_url='',
                         cancel=asyncio.Event(), deadline=time.monotonic()+45)
        self.plan, self.selected = plan, selected
        self.plans = 0
        self.indexed = False
        self.appended = False
        self.handle = None
        self.requests = []
        self.cancel_after_plan = cancelled

    async def complete(self, messages, tools, ctx, step, **kwargs):
        self.requests.append(json.dumps(dict(messages=messages, tools=tools)))
        assert len(self.requests[-1]) < 26000
        names = {t['name'] for t in tools}
        if kwargs.get('tool_choice') == 'plan_edit':
            self.plans += 1
            name, args = 'plan_edit', dict(operations=self.plan)
            if self.cancel_after_plan:
                self.cancel.set()
        elif any(o['kind']=='index' for o in self.plan) and not self.indexed:
            self.indexed = True
            name, args = 'step_rescale', rescale(self.selected['widget_id'])
        elif any(o['kind']=='append' and o['geo'] is not None for o in self.plan) and not self.handle:
            name, args = 'stats_query', query_args([next(o['geo'] for o in self.plan if o['kind']=='append')])
        elif self.handle and not self.appended:
            self.appended = True
            name, args = 'step_append', dict(widget_id=self.selected['widget_id'],handle=self.handle,position='auto',show=True)
        else:
            name, args = 'final_answer', dict(status='completed',reason=None,answer_type='widget_change',claims=[],
                verdicts=[],coverage=[],widget_refs=[],limitations=[],question=None,next_actions=[])
        assert name in names
        return dict(cost={'settled':0},model_attempt_id=str(uuid4()),tool_call=dict(call_id=str(uuid4()),name=name,arguments=args))

    async def tool(self, name, args, ctx):
        service = (WorkspaceTools(WidgetVersions(self.workspace), expires_at=self.expires_at, manifest_handle=self.manifest_handle)
                   if name in ('step_rescale','step_append','widget_annotate') else
                   EvidenceTools(self.evidence, expires_at=self.expires_at, manifest_handle=self.manifest_handle))
        result = service.call(name, args, ctx)
        if name == 'stats_query' and result['ok']:
            self.handle = result['handle']
        return result, {}


@pytest.mark.parametrize('case_id,text,plan,status', CASES, ids=[c[0] for c in CASES])
def test_recorded_followup_reaches_typed_edit_and_retains_checked_scope(db, case_id, text, plan, status):
    case = next(c for c in RECORDED['cases'] if c['id']==case_id[:5])
    assert text in [t['question'] for t in case['followups']]
    publish_recorded_cells(db, case)
    if case_id.startswith('QA062'):
        publish_recorded_cells(db, dict(id='QA062-reference',cells=RECORDED['reference_cells']))
    seed, selected = saved_widget(db, metric_id='rail.passengers' if case_id=='QA060t2' else 'rail.passenger_km')
    store = Store(db.info.dsn, db.info.dsn, seed['workspace_id'], seed['user_id'])
    message = request(seed, text, selection=[selected])
    ports, events, ctx = asyncio.run(run_edit(db,store,message,plan,selected))
    assert events[-1]['data']['status'] == status, json.dumps([e for e in events if e['type']!='data-widget'])
    assert ports.plans == 1
    assert events[-1]['data']['finish_reason'] != 'TIMEOUT'
    if status == 'awaiting_approval':
        assert WidgetVersions(db).read(ctx,selected['widget_id'])['spec']['version']==1
        assert not any(e['type']=='data-widget' for e in events)
        assert ports.handle is None  # No next operation before human acceptance.
        accept_proposal(db,dict(ctx=ctx,events=events))
    head = WidgetVersions(db).read(ctx, selected['widget_id'])
    table = head['execution']['table']
    assert len(table) == 10
    assert {row['values']['period'] for row in table} == {'2010','2011','2012','2013','2014'}
    assert {'HU','AT'} <= {row['values']['geo'] for row in table}
    if any(o['kind']=='index' for o in plan):
        field = head['spec']['view']['slots']['y']
        assert all(row['cells'][field]['value']=='100' for row in table if row['values']['period']=='2010')
        assert head['spec']['version'] >= 2
    else:
        assert head['spec']['version'] == 1
        answer = next(e['data'] for e in events if e['type']=='data-answer')
        explanation = ' '.join(answer['limitations']).lower()
        assert ('period' if case_id=='QA059t3' else 'measure') in explanation
        assert 'new statistics question' in explanation
    if case_id == 'QA062t3':
        # A new follow-up after acceptance still refuses the missing EU base.
        full = WorkspaceTools(WidgetVersions(db)).read(ctx,selected['widget_id'])
        selected = selected | dict(version=2,render_hash=full['presentation']['render_hash'])
        _,events,ctx = asyncio.run(run_edit(db,store,
            request(seed,'Add the published EU-27 total.',selection=[selected]),
            [operation('append',geo='EU27_2020')],selected))
        assert events[-1]['data']['finish_reason'] == 'BASE_MISSING'
        head = WidgetVersions(db).read(ctx,selected['widget_id'])
        table = head['execution']['table']
        assert {row['values']['geo'] for row in table} == {'HU','AT'}
        assert head['spec']['version'] == 2


def test_new_reference_uses_saved_index_and_only_the_requested_new_series(db):
    seed, selected = saved_widget(db)
    store = Store(db.info.dsn,db.info.dsn,seed['workspace_id'],seed['user_id'])
    _, events, ctx = asyncio.run(run_edit(db,store,request(seed,'Index both to 2010 = 100.',selection=[selected]),[INDEX],selected))
    assert events[-1]['data']['status']=='awaiting_approval'
    assert WidgetVersions(db).read(ctx,selected['widget_id'])['spec']['version']==1
    accept_proposal(db,dict(ctx=ctx,events=events))
    # Synthetic reference is published after the original chart. No global
    # snapshot may import it accidentally; the typed append must read it.
    publish_recorded_cells(db,dict(id='synthetic-reference',cells=[dict(geo='DE',period_key=str(year),
        value=value,value_status='observed',missing_reason=None,flags=[],cell_flags=[],
        frequency='A',unit_code='MIO_PKM',dataset='rail_pa_total')
        for year,value in zip(range(2010,2015),('100','110','120','130','140'))]))
    full = WorkspaceTools(WidgetVersions(db)).read(ctx,selected['widget_id'])
    selected = selected | dict(version=2,render_hash=full['presentation']['render_hash'])
    plan = [operation('append',geo='DE')]
    ports, events, ctx = asyncio.run(run_edit(db,store,
        request(seed,'Add Germany using the same base and years.',selection=[selected]),plan,selected))
    assert events[-1]['data']['status']=='awaiting_approval', [e for e in events if e['type']!='data-widget']
    assert WidgetVersions(db).read(ctx,selected['widget_id'])['spec']['version']==2
    assert not any(e['type']=='data-widget' for e in events)
    accept_proposal(db,dict(ctx=ctx,events=events))
    full = WidgetVersions(db).read(ctx,selected['widget_id'])
    assert full['spec']['version']==3
    assert len(full['execution']['table'])==15
    field=full['spec']['view']['slots']['y']
    values={row['values']['period']:row['cells'][field]['value'] for row in full['execution']['table'] if row['values']['geo']=='DE'}
    assert values==dict(zip(map(str,range(2010,2015)),('100','110','120','130','140')))
    assert all(full['execution']['row_lineage'][r['row_id']] for r in full['execution']['table'])


@pytest.mark.parametrize('attack', ['cancel','stale','foreign','bad_plan','wrong_tool'])
def test_plan_failures_leave_selected_chart_unchanged(db,monkeypatch,attack):
    seed,selected=saved_widget(db)
    original=selected.copy()
    store=Store(db.info.dsn,db.info.dsn,seed['workspace_id'],seed['user_id'])
    plan=[INDEX]
    if attack=='stale': selected=selected|dict(render_hash='0'*64)
    if attack=='foreign': selected=selected|dict(widget_id=str(uuid4()))
    if attack in ('stale','foreign'):
        calls_before = db.execute('SELECT count(*) FROM conv.tool_call').fetchone()[0]
        with pytest.raises(psycopg.errors.SerializationFailure, match='Selection is unavailable or stale'):
            store.admit(request(seed,'Index both to 2010 = 100.',selection=[selected]))
        assert WidgetVersions(db).read(seed,original['widget_id'])['spec']['version']==1
        assert db.execute('SELECT count(*) FROM conv.tool_call').fetchone()[0] == calls_before
        return
    if attack=='bad_plan': plan=[INDEX|dict(geo='DE')]
    if attack=='wrong_tool':
        complete=EditPorts.complete
        async def wrong(self,*args,**kwargs):
            reply=await complete(self,*args,**kwargs)
            reply['tool_call']['name']='step_rescale'
            return reply
        monkeypatch.setattr(EditPorts,'complete',wrong)
    _,events,ctx=asyncio.run(run_edit(db,store,request(seed,'Index both to 2010 = 100.',selection=[selected]),
        plan,selected,cancelled=attack=='cancel'))
    assert events[-1]['data']['status'] in ('failed','refused','cancelled')
    assert not any(e['type']=='data-widget' for e in events)
    assert WidgetVersions(db).read(ctx,original['widget_id'])['spec']['version']==1
    names=[row[0] for row in db.execute('SELECT tool_name FROM conv.tool_call WHERE agent_run_id=%s',(ctx['agent_run_id'],))]
    assert 'snapshot' not in names and 'step_rescale' not in names


def test_planner_timeout_keeps_unknown_usage_reserved_and_chart_unchanged(db, monkeypatch):
    from railway_engine.runtime.loop.ports import TurnFailure

    seed, selected = saved_widget(db)
    store = Store(db.info.dsn, db.info.dsn, seed['workspace_id'], seed['user_id'])

    async def timeout(self, *args, **kwargs):
        raise TurnFailure('TIMEOUT', 'The planning provider did not return a receipt.')

    monkeypatch.setattr(EditPorts, 'complete', timeout)
    _, events, ctx = asyncio.run(run_edit(db, store,
        request(seed, 'Index both to 2010 = 100.', selection=[selected]), [INDEX], selected))
    terminal = events[-1]['data']
    assert terminal['finish_reason'] == 'TIMEOUT'
    assert terminal['budget'] == 'reserved'
    assert terminal['spend_micros'] is None
    assert WidgetVersions(db).read(ctx, selected['widget_id'])['spec']['version'] == 1
    assert not any(e['type'] == 'data-widget' for e in events)
