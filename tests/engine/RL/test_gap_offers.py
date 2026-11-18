"""Synthetic Hungary regression; never a claim of a live publisher run."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid5, NAMESPACE_URL

import pytest

from railway_engine.ask.catalogue import ReferenceData
from railway_engine.ask.compile import compile_ask
from tests.engine.AP.fixtures import ask, snapshot, TERRITORIES


def fixture(*, alternative=True):
    data = snapshot()
    question = 'passengers in Hungary and Austria in 2010–2020'
    value = ask(); value.update(steps=[], outputs=[{'show': 'series'}])
    value['geos'] = [dict(id=g, **{'from': {'heard': name}}) for g, name in [('HU', 'Hungary'), ('AT', 'Austria')]]
    value['period'] = {'from': '2010', 'to': '2020', 'origin': {'heard': '2010–2020'}}
    for b in data['bindings']:
        b['publisher_id'] = 'ksh' if b['binding_key'].startswith('ksh.') else 'eurostat'
        b['publisher_label'] = 'Hungarian Central Statistical Office' if b['publisher_id']=='ksh' else 'Eurostat'
        if b['binding_key'] == 'eurostat.rail_pa_total.ths_pas':
            for s in [s for s in data['series'] if s['dataset_id'] == b['dataset_id'] and s['dimensions']['geo'] in ('HU','AT')]:
                for year in range(2015, 2021):
                    data['observations'] = [o for o in data['observations'] if (o['series_id'], o['period_key']) != (s['id'],str(year))]
                    data['observations'].append(observation(s['id'], year, suppressed=s['dimensions']['geo']=='HU'))
        if alternative and b['binding_key'] == 'ksh.sza0016.mio_pas':
            sid = str(uuid5(NAMESPACE_URL, 'collab-ksh'))
            data['series'].append(dict(id=sid, dataset_id=b['dataset_id'], frequency='A', dimensions=b['native_filter'] | {'geo':'HU'},
                unit_code='MIO_PAS', unit_multiplier='1000000'))
            data['observations'].extend(observation(sid, y) for y in range(2015,2021))
    reference = ReferenceData(territories=TERRITORIES)
    pipeline = compile_ask(value, data, question=question, reference=reference)
    async def compile_value(patched, context):
        return SimpleNamespace(pipeline=compile_ask(patched, data, reference=reference, **context), snapshot=data)
    return pipeline, data, dict(question=question, trusted_context={}), compile_value


def observation(sid, year, suppressed=False):
    rid = str(uuid5(NAMESPACE_URL, sid+str(year)))
    return dict(series_id=sid, period_key=str(year), record_id=rid, evidence_id=rid,
        has_value=not suppressed, value_num=None if suppressed else '144.4',
        value_status=None if suppressed else 'observed', missing_reason='suppressed' if suppressed else None,
        flags=['C'] if suppressed else [], cell_flags=[])


def compile_offers(alternative=True):
    from railway_engine.runtime.loop.gaps import gap_coverage
    from railway_engine.runtime.loop.gap_offers import build_gap_offers
    p, data, context, compile_value = fixture(alternative=alternative)
    return p, data, context, compile_value, asyncio.run(build_gap_offers(p, data, gap_coverage(p, []), context, compile_value))


def test_hungary_has_exact_separate_ksh_and_common_interval_offers():
    from railway_engine.api.stream.ask_store import validate_publish
    p, _, context, _, offers = compile_offers()
    assert [o['gap']['kind'] for o in offers] == ['separate_source', 'common_interval']
    separate, common = offers
    ksh = separate['patch']  # ask-replay/1 replaces the complete Ask.
    assert [g['id'] for g in ksh['geos']] == ['HU']
    assert ksh['publisher']['id'] == 'ksh'
    assert (ksh['period']['from'], ksh['period']['to']) == ('2015', '2020')
    assert ksh['steps'] == [] and ksh['outputs'] == [{'show': 'series'}]
    assert 'Interurban' in separate['gap']['definition']
    assert 'Hungarian' in separate['label'] and 'separate' in separate['label']
    shared = common['patch']
    assert (shared['period']['from'], shared['period']['to']) == ('2010', '2014')
    assert shared['publisher']['id'] == 'eurostat'
    validate_publish(p, context, [o['stored'] for o in offers])


def test_web_discovery_only_without_a_covering_held_alternative():
    assert not any(o['gap']['kind']=='web_discovery' for o in compile_offers()[-1])
    assert [o['gap']['kind'] for o in compile_offers(False)[-1]] == ['common_interval', 'web_discovery']


@pytest.mark.parametrize('damage', ['partial', 'missing', 'rejected'])
def test_unusable_alternative_never_promises_complete_gap_coverage(damage):
    from railway_engine.runtime.loop.gaps import gap_coverage
    from railway_engine.runtime.loop.gap_offers import build_gap_offers
    p, data, context, compile_value = fixture()
    sid=str(uuid5(NAMESPACE_URL, 'collab-ksh'))
    if damage == 'rejected':
        next(b for b in data['bindings'] if b['binding_key']=='ksh.sza0016.mio_pas')['status']='proposed'
    else:
        cell=next(o for o in data['observations'] if o['series_id']==sid)
        if damage == 'partial':cell['cell_flags']=['partial']
        else:cell.update(has_value=False,value_num=None,missing_reason='not_observed')
    offers=asyncio.run(build_gap_offers(p,data,gap_coverage(p,[]),context,compile_value))
    assert not any(o['gap']['kind']=='separate_source' for o in offers)
    assert offers[-1]['gap']['kind']=='web_discovery'


def test_click_rechecks_gap_coverage_and_definition():
    from railway_engine.runtime.loop.gap_offers import recheck_gap_offer
    p, data, _, compile_value, offers = compile_offers()
    proof = offers[0]['stored']['proof'][0]
    frozen = asyncio.run(compile_value(offers[0]['patch'], proof['gap_offer']['compile_context']))
    recheck_gap_offer(proof, frozen)
    broken = deepcopy(data)
    obs = next(o for o in broken['observations'] if o['series_id']==str(uuid5(NAMESPACE_URL, 'collab-ksh')))
    obs.update(has_value=False, value_num=None, missing_reason='suppressed')
    with pytest.raises(ValueError): recheck_gap_offer(proof, SimpleNamespace(pipeline=frozen.pipeline, snapshot=broken))
    with pytest.raises(ValueError): recheck_gap_offer(proof, frozen, now='9999-01-01T00:00:00+00:00')
    changed=deepcopy(data)
    next(b for b in changed['bindings'] if b['binding_key']=='ksh.sza0016.mio_pas')['definition_note']='Different reporting boundary'
    with pytest.raises(ValueError): recheck_gap_offer(proof, SimpleNamespace(pipeline=frozen.pipeline,snapshot=changed))


def test_offer_period_uses_a_host_catalogue_origin_not_fabricated_heard_text():
    p, _, original, _, offers = compile_offers()
    for offer in offers:
        saved=offer['stored']['proof'][0]['gap_offer']
        assert offer['patch']['period']['origin']=={'context':'gap-catalogue'}
        assert saved['compile_context']['question']==original['question']
        assert offer['patch']['period']['from']+'/'+offer['patch']['period']['to'] in saved['compile_context']['trusted_context']['gap-catalogue']


def test_gap_offers_follow_the_actual_measure_scope():
    from railway_engine.runtime.loop.gaps import gap_coverage
    from railway_engine.runtime.loop.gap_offers import build_gap_offers
    original, data, context, _ = fixture()
    value=original.ask
    value['measures'][0]['scope']={'period':deepcopy(value['period']),'frequency':deepcopy(value['frequency'])}
    value['frequency']={'value':'Q','origin':{'heard':'quarters'}}
    value['period']={'from':'2010-Q1','to':'2020-Q4','origin':{'heard':'2010-Q1–2020-Q4'}}
    context['question']+='; global quarters 2010-Q1–2020-Q4 with an annual measure override'
    reference=ReferenceData(territories=TERRITORIES)
    p=compile_ask(value,data,reference=reference,**context)
    async def preview(value, cc):
        return SimpleNamespace(pipeline=compile_ask(value,data,reference=reference,**cc),snapshot=data)
    offers=asyncio.run(build_gap_offers(p,data,gap_coverage(p,[]),context,preview))
    assert [o['gap']['kind'] for o in offers]==['separate_source','common_interval']
    assert all(o['patch']['frequency']['value']=='A' for o in offers)
