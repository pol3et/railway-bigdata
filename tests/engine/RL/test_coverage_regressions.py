"""Run-three declarations through scripted planning and the real test database."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from railway_engine.api.stream.store import Store
from railway_engine.ask.compile import CompileError
from railway_engine.ask.requirements import check_requested
from railway_engine.ask.wire import encode_ask
from .intent_fixtures import requirement
from .recorded_cells import publish_recorded_cells
from .test_planner_runtime import run_request, text_request

CASES = {c['id']:c for c in json.loads((Path(__file__).parents[2]/'fixtures/fix-coverage/recorded.json').read_text())['cases']}


@pytest.fixture
def scripted(monkeypatch):
    from . import test_planner_runtime as runtime
    from .planner_support import summary_reply
    class Provider(runtime.ScriptedPorts):
        async def complete(self,messages,tools,ctx,step,**kwargs):
            self.model_calls += 1
            if kwargs['phase']=='final': return summary_reply(messages)
            self.feedback = deepcopy(messages)
            return dict(tool_call=next(self.calls)|dict(call_id=str(uuid4())),model_attempt_id=str(uuid4()),cost={'settled':0})
    monkeypatch.setattr(runtime,'ScriptedPorts',Provider)


def replay(db,ctx,case,asks):
    publish_recorded_cells(db,case)
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Coverage replay'))
    calls=[dict(name='submit_plan',arguments=dict(ask=encode_ask(a),patch=None,base_ref=None)) for a in asks]
    return asyncio.run(run_request(db,stream,text_request(boot,case['question']),calls))


@pytest.mark.parametrize('case_id', ['QA004','QA012'])
def test_recorded_unit_declaration_can_be_repaired(db,ctx,scripted,case_id):
    case=CASES[case_id]; asks=deepcopy(case['asks'])
    asks[-1]['requested'][0]['unit']={'QA004':'MIO_TKM','QA012':'MIO_PKM'}[case_id]
    events,_,_,obs=replay(db,ctx,case,asks)
    assert events[-1]['data']['finish_reason']=='answered',obs['compile_attempts']
    assert obs['ask']['requested'][0]['unit']==asks[-1]['requested'][0]['unit']
    assert any(c['id']=='requested_outputs' and c['passed'] for c in obs['checks'])


@pytest.mark.parametrize('case_id', ['QA017','QA019','QA020','QA031'])
def test_recorded_structurally_complete_plan_passes(db,ctx,scripted,case_id):
    case=CASES[case_id]
    events,live,_,obs=replay(db,ctx,case,[case['asks'][0]])
    assert events[-1]['data']['finish_reason'] in ('answered','PARTIAL_COVERAGE'),obs['compile_attempts']
    assert not any(p['phase']=='repair' for p in obs['phases'])
    assert any(c['id']=='requested_outputs' and c['passed'] for c in obs['checks'])
    if case_id in ('QA019','QA020'):
        answer=next(e['data'] for e in events if e['type']=='data-answer')
        rank_claims=[c for c in answer['claims'] if c['value_refs'][0]['column']=='rank']
        assert rank_claims and all(' ranks ' in c['text'] and ' of ' in c['text'] for c in rank_claims)
        assert not any('value of rank' in c['text'] for c in answer['claims'])
        from railway_engine.runtime.loop.summary import summary_facts, default_draft, resolve_summary
        from railway_engine.widgets.versions.storage import read_complete
        from railway_engine.db.serving import ServingStore
        handles={r['handle'] for c in answer['claims'] for r in c['value_refs']}
        results=[read_complete(ServingStore(db),live,h) for h in handles]
        facts=summary_facts(answer,results)
        sentences=resolve_summary(default_draft(facts),facts)
        from railway_engine.calculations.contracts import validator
        validator('schema/statistics-summary.schema.json').validate(dict(
            version='statistics-summary/2',source='fallback',draft=default_draft(facts),sentences=sentences))
        assert any('ranks' in s.get('text','') for sent in sentences for s in sent['segments'])
        rank_fact=next(f for f in facts.values() if f.get('form')=='rank')
        rows=next(result['data'] for result in results if result['handle']==rank_fact['ref']['handle'])
        if case_id=='QA020':
            assert rank_fact['values']['population']==str(sum(r['cells']['rank']['value'] is not None for r in rows))
            assert any(c['text'].startswith('Germany ranks 1st of ') for c in rank_claims)
        else:
            assert int(rank_fact['values']['population'])>len(rows)==3


@pytest.mark.parametrize('operation', ['series','select_point'])
@pytest.mark.parametrize('selector', ['select_point','filter'])
def test_point_request_is_covered_by_native_selection(operation,selector):
    ask=deepcopy(CASES['QA004']['asks'][-1])
    ask['requested'][0]['operation']=operation
    ask['period'].update({'from':'2008','to':'2010'})
    ask['steps']=[dict(op='select_point',period='2009') if selector=='select_point' else
                  dict(op='filter',field='period',cmp='eq',values=['2009'],origin={'heard':'2009'})]
    ask['outputs']=[dict(show='step',step=0)]
    assert check_requested(ask)


def test_point_request_is_covered_by_single_period_native_output():
    ask=deepcopy(CASES['QA004']['asks'][-1])
    ask['requested'][0]['operation']='select_point'
    assert check_requested(ask)


def test_point_request_does_not_accept_a_multi_period_series():
    ask=deepcopy(CASES['QA004']['asks'][-1])
    ask['period']['from']='2008'
    ask['requested'][0].update(operation='select_point',start=None,end=None)
    with pytest.raises(CompileError,match='REQUEST_COVERAGE'): check_requested(ask)


def test_model_requested_schema_teaches_codes_without_losing_strictness():
    from railway_engine.ask.wire import plan_tools
    schema=next(t['parameters'] for t in plan_tools() if t['name']=='submit_plan')
    def requested(node):
        if isinstance(node,dict):
            if 'input_operation' in node.get('properties',{}): yield node
            for value in node.values(): yield from requested(value)
        elif isinstance(node,list):
            for value in node: yield from requested(value)
    declarations=list(requested(schema))
    assert declarations
    for declaration in declarations:
        assert 'CODE' in declaration['properties']['unit']['description']
        assert 'select_point' in declaration['properties']['operation']['description']
        assert declaration['additionalProperties'] is False
        assert set(declaration['required'])==set(declaration['properties'])


def test_invalid_unit_must_be_repaired_to_a_code_not_erased():
    from railway_engine.ask.requirements import retain_requested, check_declaration
    first=deepcopy(CASES['QA012']['asks'][0]['requested'])
    erased=deepcopy(first);erased[0]['unit']=None
    retained=retain_requested(first,erased,{'MIO_PKM'})
    with pytest.raises(CompileError): check_declaration({'requested':retained},{'MIO_PKM'})


def test_selected_group_members_are_bound_before_coverage():
    ask=deepcopy(CASES['QA020']['asks'][0]); ask['requested'][0]['geos']=['eu_members']
    shape=SimpleNamespace(semantics={'unit_code':'MIO_PKM'})
    assert check_requested(ask)
    assert check_requested(ask,pipeline=SimpleNamespace(geos=('AT','HU'),step_shapes=(shape,shape)))


def test_unspecified_geos_accept_the_plan_selected_set():
    ask=deepcopy(CASES['QA012']['asks'][0])
    ask['requested']=[requirement('series',start='2025',end='2025')]
    ask['steps']=[dict(op='filter',field='geo',cmp='in',values=['AT','HU'],origin={'heard':'Austria, Hungary'})]
    ask['outputs']=[dict(show='step',step=0)]
    assert check_requested(ask)


def test_missing_operation_feedback_is_typed_and_preserves_intent():
    ask=deepcopy(CASES['QA036']['asks'][0])
    ask['requested']=[requirement('change.pct',geos=['AT','HU'],start='2019',end='2020')]
    with pytest.raises(CompileError) as caught: check_requested(ask)
    feedback=getattr(caught.value,'feedback',{})
    assert feedback['missing'][0]['operation']=='change.pct'
    assert 'change.pct' in feedback['missing_operations']
    assert 'change.pct' in feedback['available_operations']
    assert 'requested[' not in caught.value.user_message


def test_summary_percentage_output_compares_its_own_unit_code():
    ask=deepcopy(CASES['QA004']['asks'][-1])
    ask['period'].update({'from':'2008','to':'2009'})
    ask['steps']=[dict(op='summary',**{'from':'2008','to':'2009'})]
    ask['outputs']=[dict(show='step',step=0)]
    ask['requested']=[requirement('summary',start='2008',end='2009',unit='percent')]
    pipeline=SimpleNamespace(geos=('HU',),step_shapes=(SimpleNamespace(semantics={'unit_code':'MIO_TKM'}),))
    assert check_requested(ask,pipeline=pipeline)
    ask['requested'][0]['unit']='count'
    with pytest.raises(CompileError,match='REQUEST_COVERAGE'): check_requested(ask,pipeline=pipeline)


@pytest.mark.parametrize('case_id', ['QA021','QA036','QA042'])
def test_recorded_missing_work_gets_repair_feedback_and_safe_partial(db,ctx,scripted,case_id):
    case=CASES[case_id]; ask=deepcopy(case['asks'][0])
    if case_id=='QA021':
        ask['requested']=[requirement('rank',start='2019',end='2025',input_operation='change.pct')]
    events,_,ports,obs=replay(db,ctx,case,[ask,ask])
    feedback=[json.loads(m['content']) for m in ports.feedback if m['role']=='tool']
    assert any('request_coverage' in f and f['request_coverage']['available_operations'] for f in feedback)
    visible=[e['data'] for e in events if e['type'] in ('data-answer','data-understood','data-progress')]
    assert 'requested[' not in json.dumps(visible)
    assert 'REQUEST_COVERAGE' not in json.dumps(visible)
    assert events[-1]['data']['status']!='completed'


def test_unsupported_operation_explains_available_alternative(db,ctx,scripted):
    case=CASES['QA004']; ask=deepcopy(case['asks'][-1])
    ask['requested'][0]['operation']='forecast'
    events,_,ports,obs=replay(db,ctx,case,[ask,ask])
    visible=json.dumps([e['data'] for e in events if e['type'] in ('data-answer','data-understood')])
    assert 'not supported' in visible and 'observed' in visible
    assert 'requested[' not in visible and 'REQUEST_COVERAGE' not in visible


def test_invalid_unit_repair_cannot_drop_a_valid_requested_calculation(db,ctx,scripted):
    case=CASES['QA004']; first=deepcopy(case['asks'][0]); repaired=deepcopy(case['asks'][-1])
    first['requested'].append(requirement('change.pct',start='2008',end='2009'))
    events,_,_,obs=replay(db,ctx,case,[first,repaired,repaired])
    assert events[-1]['data']['status']!='completed'
    assert any('change.pct' in str(attempt) for attempt in obs['compile_attempts'])


@pytest.mark.parametrize('case_id',['QA021','QA036','QA058'])
def test_missing_growth_operation_is_repaired_without_relaxing_coverage(db,ctx,scripted,case_id):
    case=deepcopy(CASES[case_id]); first=deepcopy(case['asks'][0]); repaired=deepcopy(first)
    if case_id=='QA021':
        # Bound this repair-loop fixture's provenance write below the unchanged
        # producer lease. The existing #152 replay checks the full cohort and
        # its numeric winners; here all_reporting means the captured subset.
        cohort=set(sorted({row['geo'] for row in case['cells']})[:8])
        case['cells']=[row for row in case['cells'] if row['geo'] in cohort]
    native=dict(kind='native',index=0)
    if case_id=='QA036':
        first['requested']=[requirement('series',start='2019',end='2021',unit='MIO_TKM')]+[
            requirement('rank',start=start,end=end,order='desc',unit='percent',input_operation='change.pct')
            for start,end in [('2019','2020'),('2020','2021')]]
        repaired['steps']=[dict(op='change.pct',input=native,by='geo',**{'from':start,'to':end})
            for start,end in [('2019','2020'),('2020','2021')]]+[
            dict(op='rank',order='desc',input=dict(kind='step',index=i)) for i in (0,1)]
        repaired['outputs']=[dict(show='series'),dict(show='step',step=2),dict(show='step',step=3)]
    else:
        start,end=first['period']['from'],first['period']['to']
        first['requested']=[requirement('rank',start=start,end=end,order='desc',unit='percent',input_operation='change.pct')]
        if case_id=='QA021': first['requested'].append(requirement('top_n',n=5,start=start,end=end,unit='percent',input_operation='change.pct'))
        repaired['steps']=[dict(op='change.pct',input=native,by='geo',**{'from':start,'to':end}),dict(op='rank',order='desc')]
        if case_id=='QA021':
            repaired['steps'].append(dict(op='top_n',n=5))
            # The trace also used an unregistered named default; the scripted
            # repair supplies the question's explicit cohort witness.
            repaired['geo_set']['from']={'heard':'countries'}
            repaired['frequency']['origin']={'heard':'annual'}
        repaired['outputs']=[dict(show='step',step=len(repaired['steps'])-1)]
    repaired['requested']=deepcopy(first['requested'])
    events,_,ports,obs=replay(db,ctx,case,[first,repaired])
    assert events[-1]['data']['finish_reason'] in ('answered','PARTIAL_COVERAGE'),obs['compile_attempts']
    assert obs['compile_attempts'][0]['accepted'] is False
    assert any(c['id']=='requested_outputs' and c['passed'] for c in obs['checks'])
    assert all(c['input_refs'] for c in obs['cells'] if c['value'] is not None)
    assert any(c['unit']=='percent' and c['value'] is not None for c in obs['cells'])


@pytest.mark.parametrize('value,suffix', [('1','st'),('2','nd'),('3','rd'),('11','th'),('12','th'),('13','th'),('21','st')])
def test_rank_ordinals_use_checked_integer(value,suffix):
    from railway_engine.runtime.loop.measures import ordinal_suffix
    assert ordinal_suffix(value)==suffix
