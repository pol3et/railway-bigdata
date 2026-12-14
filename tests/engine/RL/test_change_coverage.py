"""Endpoint summaries deliver both registered changes, without reading prose."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from railway_engine.ask.compile import CompileError
from railway_engine.ask.requirements import check_requested
from tests.engine.AP.fixtures import ask
from .intent_fixtures import requirement


def summary_request(operation, unit):
    value = ask()
    value['steps'] = [dict(op='summary', **{'from': '2010', 'to': '2015'})]
    value['outputs'] = [dict(show='series'), dict(show='step', step=0)]
    value['requested'] = [requirement(operation, geos=['HU', 'AT'], start='2010', end='2015',
                                      across='geo', input_operation='series', unit=unit)]
    return value


def checked_pipeline():
    return SimpleNamespace(geos=('HU', 'AT'), step_shapes=(
        SimpleNamespace(semantics={'unit_code': 'THS_PAS'}),))


@pytest.mark.parametrize('operation,unit', [('change.pct', 'percent'), ('change.diff', 'THS_PAS')])
def test_published_summary_satisfies_each_declared_change(operation, unit):
    value = summary_request(operation, unit)
    assert check_requested(value)
    assert check_requested(value, pipeline=checked_pipeline())


def test_explicit_change_grouping_matches_its_by_parameter():
    value = summary_request('change.pct', 'percent')
    value['steps'] = [dict(op='change.pct', by='geo', **{'from': '2010', 'to': '2015'})]
    pipeline = checked_pipeline()
    pipeline.step_shapes[0].semantics['unit_code'] = 'percent'
    assert check_requested(value, pipeline=pipeline)


@pytest.mark.parametrize('mutation', ['hidden', 'country', 'period', 'source', 'input', 'frequency'])
def test_summary_does_not_cover_a_different_or_unpublished_request(mutation):
    value = summary_request('change.pct', 'percent')
    req = value['requested'][0]
    if mutation == 'hidden': value['outputs'] = [dict(show='series')]
    elif mutation == 'country': req['geos'] = ['DE']
    elif mutation == 'period': req['end'] = '2014'
    elif mutation == 'source': req['source'] = 1
    elif mutation == 'input': req['input_operation'] = 'unit_scale'
    elif mutation == 'frequency': req['frequency'] = 'Q'
    with pytest.raises(CompileError, match='REQUEST_COVERAGE'):
        check_requested(value, pipeline=checked_pipeline())


@pytest.mark.parametrize('operation,unit', [('change.pct', 'THS_PAS'), ('change.diff', 'percent')])
def test_each_summary_change_keeps_its_own_unit(operation, unit):
    with pytest.raises(CompileError, match='REQUEST_COVERAGE'):
        check_requested(summary_request(operation, unit), pipeline=checked_pipeline())


def test_later_aggregate_does_not_publish_each_countrys_percentage_change():
    value = summary_request('change.pct', 'percent')
    value['steps'].append(dict(op='aggregate', fn='mean', across='geo', missing='available'))
    value['outputs'] = [dict(show='step', step=1)]
    pipeline = checked_pipeline()
    pipeline.step_shapes += (deepcopy(pipeline.step_shapes[0]),)
    with pytest.raises(CompileError, match='REQUEST_COVERAGE'):
        check_requested(value, pipeline=pipeline)


def test_active_endpoint_recipe_uses_a_native_branch_and_checked_output_units():
    from railway_engine.skills.registry import load_registry
    from railway_engine.ask.requirements import check_declaration
    from tests.engine.AP.test_arithmetic_compile import compile_steps

    cards = load_registry().skills['statistics'].recipes
    card = next(card for card in cards if card['id'] == 'wire-origins')
    example = card['endpoint_changes']
    value = ask() | {key: deepcopy(example[key]) for key in ('steps', 'outputs', 'requested')}
    assert len(value['steps']) == 1
    assert value['steps'][0]['input'] == {'kind': 'native', 'index': 0}
    check_declaration(value, {'THS_PAS', 'percent'})
    pipeline = compile_steps(value['steps'], a=value)
    assert check_requested(value, pipeline=pipeline)
