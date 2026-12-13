"""QA001–009/018/022: execute saved patches, not just their declarations."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from railway_engine.ask.compile import apply_patch, compile_ask
from railway_engine.ask.execute import execute_pipeline
from railway_engine.runtime.loop.offers import build_offers
from tests.engine.AP.fixtures import ask, snapshot


def policy():
    from railway_engine.skills.registry import default_registry
    from railway_engine.rules.types import SkillPolicy
    skill = default_registry().active['statistics']
    return SkillPolicy(skill.id,skill.version,skill.operations,skill.rules,skill.pins_sha256)


def reading(*, geos=('AT',), steps=(), outputs=None, first='2014', last='2014'):
    value = ask(2)
    value.update(geos=[{'id': g, 'from': {'context': 'test'}} for g in geos],
        geo_set=None, highlight=[], steps=deepcopy(list(steps)),
        outputs=outputs or [{'show': 'series'}],
        period={'from': first, 'to': last, 'origin': {'context': 'test'}})
    value['measures'][0]['from'] = {'context': 'test'}
    return value, {'question': '', 'trusted_context': {'test': [*geos, 'rail.passenger_km', first+'/'+last, '2000']}}


def candidates(value, context, data):
    pipeline = compile_ask(value, data, skill=policy(), **context)
    async def preview(patched):
        return SimpleNamespace(pipeline=compile_ask(patched, data, skill=policy(), **context), snapshot=data)
    offers = asyncio.run(build_offers(pipeline, preview, snapshot=data, context=context))
    return pipeline, [o for o in offers if o['kind'] == 'suggestion']


def execute_offer(db, pipeline, item, context, data):
    value = apply_patch(pipeline.ask, item['stored']['patch'])
    plan = compile_ask(value, data, skill=policy(), **context)
    result = execute_pipeline(plan, data, db)
    tables = [result['sources'][0] if o['show']=='series' else result['steps'][o['step']] for o in plan.outputs]
    assert any(r['cells'].get('value', {}).get('value') is not None for t in tables for r in t['table'])
    return plan, tables


@pytest.mark.parametrize('metric,related,label,unit', [
    ('rail.passenger_km','rail.passengers','Rail passengers','THS_PAS'),
    ('rail.passengers','rail.passenger_km','Rail passenger-kilometres','MIO_PKM'),
    ('rail.freight_tonnes','rail.freight_tonne_km','Rail freight tonne-kilometres','MIO_TKM'),
    ('rail.freight_tonne_km','rail.freight_tonnes','Rail freight tonnes','THS_T'),
])
def test_single_country_rank_offer_really_widens_and_every_label_matches_execution(db,metric,related,label,unit):
    value, context = reading()
    value['measures'][0]['metric']=metric
    context['trusted_context']['test'].append(metric)
    data = snapshot()
    pipeline, offers = candidates(value, context, data)
    assert any('Rank' in o['label'] for o in offers)
    for item in offers:
        plan, tables = execute_offer(db, pipeline, item, context, data)
        if 'Rank' in item['label']:
            rows = tables[-1]['table']
            assert len({r['values']['geo'] for r in rows}) > 1
            assert 'EU27_2020' not in {r['values']['geo'] for r in rows}
            assert all('rank' in r['cells'] for r in rows)
        elif label in item['label']:
            assert plan.sources[0]['metric_id'] == related
            assert tables[0]['columns'][-1]['unit_code'] == unit
        else:
            pytest.fail('An offered label needs an execution assertion: '+item['label'])


@pytest.mark.parametrize('outputs', [
    [{'show': 'series', 'source': None}],
    [{'show': 'series'}, {'show': 'step', 'step': 0}],
    [{'show': 'step', 'step': 0}],
])
def test_native_view_already_visible_is_never_offered(outputs):
    # Selecting the only period renders the same cells as the native series.
    value, context = reading(steps=[{'op':'select_point','period':'2014'}], outputs=outputs)
    _, offers = candidates(value, context, snapshot())
    assert not any('native series' in o['label'].lower() for o in offers)


def test_top_five_offers_full_ranking_and_every_patch_executes(db):
    value, context = reading(geos=('AT','HU','DE','FR','PL','CH'),
        steps=[{'op':'select_point','period':'2014'}, {'op':'rank','order':'desc'}, {'op':'top_n','n':5}],
        outputs=[{'show':'step','step':2}])
    pipeline, offers = candidates(value, context, snapshot())
    full = next(o for o in offers if 'full ranking' in o['label'].lower())
    for item in offers:
        _, tables = execute_offer(db, pipeline, item, context, snapshot())
        if item is full:
            assert len(tables[-1]['table']) == 6
            assert [r['cells']['rank']['value'] for r in tables[-1]['table']] == ['1','2','3','4','5','6']
        else:
            assert 'native series' in item['label'].lower()
            assert 'rank' not in tables[0]['table'][0]['cells']


@pytest.mark.parametrize('comparison',['gt','lt'])
def test_threshold_offer_changes_threshold_in_its_native_unit_not_top_n(db,comparison):
    value, context = reading(geos=('AT','HU','DE','FR','PL','CH'),
        steps=[{'op':'select_point','period':'2014'},
               {'op':'filter','field':'value','cmp':comparison,'values':['2000'],'origin':{'context':'test'}},
               {'op':'rank','order':'desc'}], outputs=[{'show':'step','step':2}])
    data = snapshot()
    pipeline, offers = candidates(value, context, data)
    original = execute_pipeline(pipeline,data,db)
    assert not any('top five' in o['label'].lower() for o in offers)
    changed = next(o for o in offers if 'threshold' in o['label'].lower())
    for item in offers:
        plan, tables = execute_offer(db, pipeline, item, context, data)
        if item is changed:
            threshold = next(s for s in plan.steps if s['op']=='filter')
            assert threshold['values'] != ['2000']
            assert threshold['values'][0] in item['label'].replace(',', '')
            assert 'million passenger-km' in item['label']
            assert len(tables[-1]['table']) > len(original['steps'][-1]['table'])
        else:
            assert 'native series' in item['label'].lower()


def test_saved_single_country_suggestions_reopen_and_execute_their_scope_without_model(db,ctx):
    from railway_engine.api.stream.store import Store
    from . import test_planner_runtime as harness
    value = harness.planned_ask()
    value.update(steps=[],outputs=[{'show':'series'}])
    value['period']={'from':'2014','to':'2014','origin':{'heard':'2014'}}
    stream = Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()),title='Saved decision actions'))
    events, _, _, _ = asyncio.run(harness.run_request(db,stream,
        harness.text_request(boot,'rail passenger kilometres AT 2014'),harness.plan_calls(value)))
    assert events[-1]['data']['status']=='completed'
    items = next(e['data']['items'] for e in events if e['type']=='data-suggestions')
    assert len(items)==2
    assert any(p['part']['type']=='data-suggestions' for p in stream.snapshot(boot['report_id'])['parts'])
    for item in items:
        before=stream.snapshot(boot['report_id'])['widgets']
        child, child_ctx, ports, observation = asyncio.run(harness.run_request(db,stream,
            boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=item['action'])))
        added=harness.accept_saved_addition(db,stream,boot,before,child,child_ctx)
        assert ports.model_calls==0
        if 'Rank' in item['label']:
            rows = added['render_tables']['main']
            assert len({r['values']['geo'] for r in rows})>1
            assert any(c['key'].endswith(':rank') for c in observation['cells'])
        else:
            assert 'Rail passengers' in item['label']
            assert observation['ask']['measures'][0]['metric']=='rail.passengers'
            assert {c['unit'] for c in observation['cells']}=={'THS_PAS'}
