"""Run-three routes/plans; explicit repairs, real compiler, cells and widgets."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4

import pytest

from railway_engine.api.stream.store import Store
from railway_engine.ask.wire import encode_ask
from .recorded_cells import publish_recorded_cells
from .test_coverage_regressions import scripted
from .test_planner_runtime import run_request, text_request

CASES = json.loads((Path(__file__).parents[2]/'fixtures/RL/held-values.json').read_text())['cases']


def replay(db, ctx, monkeypatch, case, asks):
    from . import routing_support
    original = routing_support.routed_ports
    def install(ports, skill_id, **kwargs):
        original(ports, skill_id, **kwargs)
        complete = ports.complete
        async def call(*args, **options):
            result = await complete(*args, **options)
            if options.get('phase') == 'route':
                result['tool_call']['arguments'] = deepcopy(case['route'])
            return result
        ports.complete = call
    monkeypatch.setattr(routing_support, 'routed_ports', install)
    publish_recorded_cells(db, case)
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='Held-value replay'))
    calls = [dict(name='submit_plan', arguments=dict(ask=encode_ask(a), patch=None, base_ref=None)) for a in asks]
    return asyncio.run(run_request(db, stream, text_request(boot, case['question']), calls))


@pytest.mark.parametrize('placement', ['geo_set', 'references', 'geos'])
def test_qa005_published_aggregate_is_a_native_cell(db, ctx, monkeypatch, scripted, placement):
    case = CASES['QA005']
    first = deepcopy(case['plans'][0]['ask'])
    repaired = deepcopy(first)
    # #162 requires canonical operation/unit codes. This is a scripted repair,
    # not a claim that a hosted planner produced it.
    repaired['requested'][0]['operation'] = 'select_point'
    repaired['publisher'] = None  # The held binding supplies the publisher.
    entity = deepcopy(repaired['geo_set'])
    if placement != 'geo_set':
        repaired['geo_set'] = None
        repaired[placement] = [entity]
    events, live, ports, obs = replay(db, ctx, monkeypatch, case, [first, repaired])
    assert events[-1]['data']['finish_reason'] == 'answered', obs['compile_attempts']
    assert obs['pipeline']['geos'] == ['EU27_2020']
    answer = next(e['data'] for e in events if e['type']=='data-answer')
    assert len(answer['claims']) == 1
    assert '386741' in answer['claims'][0]['text']
    assert any('publisher aggregate' in str(e['data']) for e in events if e['type']=='data-assumptions')
    for widget in (e['data'] for e in events if e['type']=='data-widget'):
        full = asyncio.run(ports.widget(live, widget['widget_id'], None))
        assert full['presentation']['render_tables']['main'][0]['values']['_vw_display']=='386741'
    assert all(c['input_refs'] for c in obs['cells'] if c['value'] is not None)


@pytest.mark.parametrize('selection', ['point', 'native'])
def test_qa006_source_specific_point_survives_interpretation_recovery(db, ctx, monkeypatch, scripted, selection):
    case = CASES['QA006']
    repaired = deepcopy(case['plans'][-1]['ask'])
    repaired['requested'][0]['unit'] = 'MIO_PAS'  # Explicit #162 code repair.
    if selection == 'native':
        repaired.update(steps=[], outputs=[{'show':'series'}])
    # The old trace predates #162: use the native unit in its declaration to
    # isolate the recorded undo failure from the separate unit obligation.
    events, _, ports, obs = replay(db, ctx, monkeypatch, case, [repaired])
    assert events[-1]['data']['finish_reason']=='answered', [m for m in ports.feedback if m['role']=='tool']
    answer = next(e['data'] for e in events if e['type']=='data-answer')
    assert len(answer['claims']) == 1 and '146.9' in answer['claims'][0]['text']
    assert 'MIO_PAS' in answer['claims'][0]['text']
    assert obs['pipeline']['sources'][0]['binding_id']=='ksh.sza0016.mio_pas'
    understood = next(e['data']['text'] for e in events if e['type']=='data-understood')
    assert 'Interurban passenger transport' in understood and 'not assumed equivalent' in understood
    assert all(c['input_refs'] for c in obs['cells'] if c['value'] is not None)


@pytest.mark.parametrize('aggregate', ['EU27_2020', 'EU28', 'EU27_2007'])
def test_catalogue_aggregates_keep_their_native_cell_identity(aggregate):
    from railway_engine.ask.compile import compile_ask
    from tests.engine.AP.fixtures import snapshot
    snap = snapshot()
    for series in snap['series']:
        if series['dimensions']['geo']=='EU27_2020':
            series['dimensions']['geo']=aggregate
    ask = deepcopy(CASES['QA005']['plans'][0]['ask'])
    ask.update(period={'from':'2025','to':'2025','origin':{'heard':'2025'}},
               publisher=None, steps=[], outputs=[{'show':'series'}])
    ask['geo_set']={'id':aggregate,'from':{'heard':aggregate}}
    ask.pop('requested')
    plan = compile_ask(ask, snap, question=f'rail passenger-km {aggregate} 2025')
    assert plan.geos==(aggregate,) and plan.set_proof is None
    assert plan.expected_cells==(('s1',aggregate,'2025'),)
    assert plan.ask['geo_set'] is None and plan.ask['geos'][0]['id']==aggregate


def test_member_sets_and_country_comparison_references_keep_their_roles():
    from railway_engine.ask.catalogue import ReferenceData
    reference=ReferenceData()
    ask=deepcopy(CASES['QA005']['plans'][0]['ask'])
    ask['geo_set']['id']='eu27_2020'
    assert reference.native_aggregate_scope(ask)==ask
    ask.update(geo_set=None, geos=[{'id':'HU','from':{'heard':'Hungary'}}],
               references=[{'id':'EU27_2020','from':{'heard':'EU-27'}}])
    assert reference.native_aggregate_scope(ask)==ask


def test_single_interpretation_without_two_recoveries_is_disclosed():
    from railway_engine.ask.compile import compile_ask
    from railway_engine.rules.types import SkillPolicy
    from tests.engine.AP.fixtures import snapshot
    from tests.engine.SS.fixtures import ask_value
    ask = ask_value(geos=('AT',), first='2010', last='2010', metric='rail.passengers')
    ask['measures'][0]['from']={'heard':'train travellers'}
    plan=compile_ask(ask, snapshot(), question='train travellers AT 2010',
        skill=SkillPolicy('statistics','test',(),('plan',),'a'*64))
    assert plan.coverage['observed']==1 and not plan.corrections
    assert any(a['code']=='ENTITY_READING' and 'train travellers' in a['text'] for a in plan.assumptions)
