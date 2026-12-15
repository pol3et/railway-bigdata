"""Offline QA trace replays; provider calls are scripted, database paths are real."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
from uuid import uuid4

import pytest

from railway_engine.api.stream.store import Store
from railway_engine.ask.wire import encode_ask, encode_patch
from .test_planner_runtime import run_request, text_request

CASES = {c['id']: c for c in json.loads((Path(__file__).parents[2]/'fixtures/fix-plan/recorded.json').read_text())['cases']}


def scripted_trace_repairs(monkeypatch):
    from . import test_planner_runtime as runtime
    from .planner_support import summary_reply
    class Repairs(runtime.ScriptedPorts):
        async def complete(self,messages,tools,ctx,step,**kwargs):
            self.model_calls += 1
            if kwargs['phase']=='final': return summary_reply(messages)
            call=next(self.calls)
            assert call['name'] in {tool['name'] for tool in tools}
            return dict(tool_call=call|dict(call_id=str(uuid4())),model_attempt_id=str(uuid4()),cost={'settled':0})
    monkeypatch.setattr(runtime,'ScriptedPorts',Repairs)


@pytest.mark.parametrize('case_id,host_clock_ahead', [
    pytest.param(ident, 0, id=ident) for ident in ('QA003','QA014','QA027','QA030','QA033','QA036','QA038')
] + [pytest.param('QA003', 60, id='QA003-host-clock-ahead')])
def test_old_trace_submission_is_rejected_then_corrected_without_losing_intent(db,ctx,monkeypatch,case_id,host_clock_ahead):
    from .intent_fixtures import annotated, corrected
    from .recorded_cells import publish_recorded_cells
    if host_clock_ahead:
        from . import recorded_cells
        class Ahead(datetime):
            @classmethod
            def now(cls, tz=None):
                return super().now(tz) + timedelta(seconds=host_clock_ahead)
        # Exercise the historical host-clock dependency without altering the
        # stream's real database cut or its future-value guard.
        monkeypatch.setattr(recorded_cells, 'datetime', Ahead, raising=False)
    scripted_trace_repairs(monkeypatch)
    case=CASES[case_id]; publish_recorded_cells(db,case)
    calls=[dict(name='submit_plan',arguments=dict(ask=encode_ask(a),patch=None,base_ref=None))
           for a in (annotated(case),corrected(case))]
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Recorded wrong plan repair'))
    events,_,_,obs=asyncio.run(run_request(db,stream,text_request(boot,case['question']),calls))
    assert events[-1]['data']['finish_reason'] in ('answered','PARTIAL_COVERAGE'),obs['compile_attempts']
    assert obs['compile_attempts'][0]['accepted'] is False
    assert obs['compile_attempts'][0]['violations'][0].startswith('REQUEST_COVERAGE')
    assert obs['ask']['requested']==annotated(case)['requested']
    assert any(c['passed'] is False and 'REQUEST_COVERAGE' in c['reason'] for c in obs['checks'])
    assert any(c['id']=='requested_outputs' and c['passed'] for c in obs['checks'])


@pytest.mark.parametrize('case_id', ['QA003','QA014','QA021','QA027','QA030','QA033','QA036','QA038'])
def test_recorded_wrong_plan_fails_requested_output_done_check(case_id):
    from railway_engine.ask.requirements import check_requested
    from railway_engine.ask.compile import CompileError
    from .intent_fixtures import annotated
    with pytest.raises(CompileError, match='REQUEST_COVERAGE'):
        check_requested(annotated(CASES[case_id]))


@pytest.mark.parametrize('cmp,values', [('gte',['2011']),('not_in',['2011'])])
def test_requested_time_scope_cannot_be_narrowed_by_a_filter(cmp,values):
    from railway_engine.ask.requirements import check_requested
    from railway_engine.ask.compile import CompileError
    from .intent_fixtures import corrected
    value=corrected(CASES['QA030'])
    value['steps'].insert(0,dict(op='filter',field='period',cmp=cmp,values=values,origin={'heard':'2011'}))
    value['outputs']=[dict(show='step',step=1)]
    with pytest.raises(CompileError,match='REQUEST_COVERAGE'):
        check_requested(value)


def test_requested_native_unit_is_checked_against_the_compiled_source():
    from types import SimpleNamespace
    from railway_engine.ask.requirements import check_requested
    from railway_engine.ask.compile import CompileError
    from .intent_fixtures import requirement
    value=deepcopy(CASES['QA003']['calls'][0]['arguments']['ask'])
    value['requested']=[requirement('series',unit='THS_T')]
    check_requested(value)
    plan=SimpleNamespace(geos=('AT',),sources=({'unit_code':'THS_T'},))
    assert check_requested(value,pipeline=plan)
    value['requested'][0]['unit']='MIO_T'
    with pytest.raises(CompileError,match='REQUEST_COVERAGE'):
        check_requested(value,pipeline=plan)


def test_invalid_requested_period_is_a_named_coverage_failure():
    from railway_engine.ask.requirements import check_requested
    from railway_engine.ask.compile import CompileError
    from .intent_fixtures import corrected
    value=corrected(CASES['QA030'])
    value['requested'][0]['start']='not-a-period'
    with pytest.raises(CompileError,match='REQUEST_COVERAGE'):
        check_requested(value)


def test_requested_country_cannot_be_removed_after_the_calculation():
    from railway_engine.ask.requirements import check_requested
    from railway_engine.ask.compile import CompileError
    from .intent_fixtures import corrected
    value=corrected(CASES['QA030'])
    value['steps'].append(dict(op='filter',field='geo',cmp='not_in',values=['AT'],origin={'heard':'AT'}))
    value['outputs']=[dict(show='step',step=1)]
    with pytest.raises(CompileError,match='REQUEST_COVERAGE'):
        check_requested(value)


@pytest.mark.parametrize('case_id', ['QA003','QA014','QA021','QA027','QA030','QA033','QA036','QA038'])
def test_corrected_reading_executes_and_covers_declared_request(db, ctx, case_id, caplog):
    from .intent_fixtures import corrected
    from .recorded_cells import publish_recorded_cells
    case = CASES[case_id]
    publish_recorded_cells(db,case)
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='Corrected recorded reading'))
    value = corrected(case)
    calls = [dict(name='submit_plan',arguments=dict(ask=encode_ask(value),patch=None,base_ref=None))]
    with caplog.at_level('DEBUG',logger='railway_engine.runtime.loop.statistics_turn'):
        events, _, _, obs = asyncio.run(run_request(db,stream,text_request(boot,case['question']),calls))
    assert events[-1]['data']['finish_reason'] in ('answered','PARTIAL_COVERAGE'), (obs['compile_attempts'],caplog.text)
    assert any(c['id']=='requested_outputs' and c['passed'] for c in obs['checks'])
    assert all(c['input_refs'] for c in obs['cells'] if c['value'] is not None)
    values = [Decimal(c['value']) for c in obs['cells'] if c['value'] is not None]
    for expected in case['numbers']:
        if expected['role']=='required_output' and expected.get('value') is not None:
            assert any(abs(v-Decimal(expected['value'])) < Decimal('0.000001') for v in values), (case_id,expected,values)
    if case_id=='QA003':
        assert all(c['unit']=='MIO_T' for c in obs['cells'] if c['value'] is not None)
    if case_id=='QA021':
        rows=next(e['data']['render_tables']['main'] for e in events if e['type']=='data-widget')
        assert [r['values']['geo'] for r in rows]==['LI','HR','SI','PT','ES']
        assert [r['values']['rank'] for r in rows]==['1','2','3','4','5']
    if case_id=='QA033':
        claims=next(e['data']['claims'] for e in events if e['type']=='data-answer')
        assert any('min across time' in c['text'] and '2013' in c['text'] for c in claims)
        assert any('max across time' in c['text'] and '2010' in c['text'] for c in claims)
    if case_id=='QA038':
        claims=next(e['data']['claims'] for e in events if e['type']=='data-answer')
        assert any('Derived quarterly sum' in c['text'] and 'coverage may differ' in c['text'] for c in claims)
        assert any(c['relation']=='observed' and '16145' in c['text'] for c in claims)


def calls_for(case):
    calls = deepcopy(case['calls'])
    for call in calls:
        call.pop('seq')
        args = call['arguments']
        if call['name'] == 'submit_plan':
            if args['ask'] is not None:
                from .intent_fixtures import READINGS
                args['ask']['requested']=deepcopy(READINGS[case['id']])
                args['ask'] = encode_ask(args['ask'])
            if args['patch'] is not None:
                args['patch'] = encode_patch(args['patch'])
    return calls


@pytest.mark.parametrize('case_id,expected', [('QA024','4271'), ('QA025','1.5539559014267185'), ('QA026','3.32392996863534')])
def test_recorded_binary_plan_publishes_checked_result(db, ctx, case_id, expected, caplog):
    case = CASES[case_id]
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='Recorded binary plan'))
    with caplog.at_level('DEBUG', logger='railway_engine.runtime.loop.statistics_turn'):
        events, _, _, observation = asyncio.run(run_request(db, stream, text_request(boot, case['question']), calls_for(case)))
    assert events[-1]['data']['finish_reason'] == 'answered', caplog.text
    values = [Decimal(c['value']) for c in observation['cells'] if c['value'] is not None and c['operation']]
    assert any(abs(v-Decimal(expected)) < Decimal('0.00000001') for v in values)
    assert all(c['input_refs'] for c in observation['cells'] if c['value'] is not None)


@pytest.mark.parametrize('case_id', ['QA031', 'QA032'])
def test_single_period_recorded_country_statistic_needs_no_repair(db, ctx, case_id, caplog):
    case = CASES[case_id]
    # The test catalogue holds AT/HU; the requested five-country cohort is
    # published through the same fixture publisher, never read from the demo.
    from .recorded_cells import publish_recorded_cells
    publish_recorded_cells(db,case)
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='Recorded aggregate plan'))
    with caplog.at_level('DEBUG', logger='railway_engine.runtime.loop.statistics_turn'):
        events, _, ports, observation = asyncio.run(run_request(db, stream, text_request(boot, case['question']),
            [c for c in calls_for(case) if c['name']=='submit_plan'][:1]))
    assert events[-1]['data']['finish_reason'] == 'answered', caplog.text
    assert all(p['phase'] != 'repair' for p in observation['phases'])
    assert [Decimal(c['value']) for c in observation['cells'] if c['value'] is not None]==[Decimal(case['numbers'][0]['value'])]


def test_repeated_invalid_plan_returns_checked_native_partial(db, ctx, monkeypatch):
    from .intent_fixtures import corrected
    scripted_trace_repairs(monkeypatch)
    case=CASES['QA024']; value=corrected(case)
    value['steps'][0]['right']['source']={'kind':'step','index':0}
    call=dict(name='submit_plan',arguments=dict(ask=encode_ask(value),patch=None,base_ref=None))
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Nonconvergent plan'))
    events,_,ports,obs=asyncio.run(run_request(db,stream,text_request(boot,case['question']),[call]*3))
    assert events[-1]['data']['status']=='partial'
    assert events[-1]['data']['finish_reason'].startswith('NO_PROGRESS:STEP_TYPE')
    assert len([p for p in obs['phases'] if p['tool_name']=='submit_plan'])==2
    assert obs['cells'] and obs['not_applied']
    assert any(c['passed'] is False and 'STEP_TYPE' in c['reason'] for c in obs['checks'])
