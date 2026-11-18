"""Navigation over the pair, aggregate and selected-source publication shapes."""
from copy import deepcopy

import pytest

from railway_engine.ask.compile import compile_ask
from railway_engine.runtime.loop.suggestions import visible_cells
from .test_decision_offers import candidates, policy, reading
from tests.engine.AP.fixtures import snapshot


@pytest.mark.parametrize('operation',['geo_difference','aggregate'])
def test_visible_cells_accept_checked_pair_and_aggregate_subjects(operation):
    value, context = reading(geos=('AT','HU'))
    operand=lambda geo: dict(source=dict(kind='native',index=0),geo=geo)
    value['steps'] = ([dict(op='geo_difference',left=operand('AT'),right=operand('HU'))]
        if operation=='geo_difference' else [dict(op='aggregate',fn='mean',across='geo',missing='available')])
    value['outputs']=[dict(show='step',step=0)]
    data=snapshot()
    plan=compile_ask(value,data,skill=policy(),**context)
    assert visible_cells(plan,data)
    _, offers=candidates(value,context,data)
    assert any('native series' in offer['label'] for offer in offers)


def test_selected_native_source_does_not_hide_another_missing_native_view():
    value, context=reading(geos=('AT','HU'),first='2010',last='2014')
    value['measures'].append(dict(metric='rail.passengers',**{'from':{'context':'test'}}))
    context['trusted_context']['test'].append('rail.passengers')
    value['steps']=[dict(op='select_point',period='2014',input=dict(kind='native',index=1)),dict(op='rank',order='desc')]
    value['outputs']=[dict(show='series',source=0),dict(show='step',step=1)]
    _, offers=candidates(value,context,snapshot())
    assert any('native series' in offer['label'] for offer in offers)
