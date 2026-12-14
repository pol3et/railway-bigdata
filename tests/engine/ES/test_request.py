"""The host validates typed structure; language interpretation is model-owned."""
from copy import deepcopy
import pytest

from railway_engine.runtime.routing.edit_request import resolve_edit_request
from railway_engine.statistics.types import ScopeError
from .plans import op, INDEX, APPEND, STATUS

SELECTION = [dict(kind='widget', widget_id='00000000-0000-0000-0000-000000000001', version=1,
    render_hash='a'*64, row_ids=[], keys={}, column=None, range=None, passage_id=None, char_span=None)]


def resolve(operations, selection=SELECTION):
    return resolve_edit_request(dict(operations=operations), selection=selection)


def test_typed_plan_keeps_every_operation_and_dependency():
    slots = resolve([INDEX,op('append'),STATUS])
    assert [o.kind for o in slots.operations] == ['index','append','status']
    assert slots.operations[0].base_period == '2010'
    assert slots.operations[1].geo is None
    assert slots.operations[1].depends_on == ('1',)
    assert slots.operations[2].status == 'estimated'


@pytest.mark.parametrize('base,scale',[('2010','100'),('2010','100.0'),('2010-Q2','1')])
def test_base_and_decimal_parameters_are_preserved(base,scale):
    value=resolve([op('index',base_period=base,scale=scale)]).operations[0]
    assert (value.base_period,value.scale)==(base,scale)


@pytest.mark.parametrize('patch',[
    dict(base_period=None),dict(base_period='2010 secretly'),dict(base_period='2010 or 2011'),
    dict(scale='0'),dict(scale='-2'),dict(scale='NaN'),dict(geo='AT'),
    dict(kind='delete'),dict(extra='unrecognized'),
])
def test_malformed_or_mixed_operation_parameters_are_rejected(patch):
    with pytest.raises(ScopeError,match='edit plan|Indexing'):
        resolve([INDEX|patch])


@pytest.mark.parametrize('operations', [[],[STATUS]*9,[INDEX,INDEX],[APPEND,APPEND]])
def test_empty_oversized_or_conflicting_plans_fail_closed(operations):
    with pytest.raises(ScopeError): resolve(operations)


def test_unsupported_clause_does_not_erase_supported_work():
    slots=resolve([INDEX,op('filter_period'),op('swap_measure'),op('unsupported')])
    assert [o.kind for o in slots.operations]==['index','filter_period','swap_measure','unsupported']


@pytest.mark.parametrize('field,value',[('row_ids',['a']),('keys',{'geo':'HU'}),('column','value'),('kind','mark')])
def test_whole_widget_only(field,value):
    with pytest.raises(ScopeError): resolve([INDEX],[SELECTION[0]|{field:value}])


@pytest.mark.parametrize('selection',[[],[SELECTION[0],SELECTION[0]],[{}]])
def test_exactly_one_complete_selection(selection):
    with pytest.raises(ScopeError): resolve([INDEX],selection)


def test_plain_text_cannot_act_as_an_authorized_plan():
    with pytest.raises(ScopeError):
        resolve_edit_request('Index to 2010',selection=SELECTION)


@pytest.mark.parametrize('base', ['2010', '2010-Q2'])
def test_index_with_only_base_period_defaults_visibly_to_100(base):
    plan = op('index', base_period=base, scale=None)
    original = deepcopy(plan)
    value = resolve([plan]).operations[0]
    assert (value.base_period, value.scale) == (base, '100')
    assert value.label == f'Index to {base} = 100'
    assert plan == original


def test_typed_chart_operation_can_target_the_widget_behind_a_selected_cell():
    pin=SELECTION[0]|dict(kind='cell',row_ids=['saved-row'],column='value',keys={'geo':'CZ','period':'2018'})
    slots=resolve([op('view',preset='bar')],[pin])
    assert slots.widget_id==pin['widget_id']
    with pytest.raises(ScopeError):resolve([INDEX],[pin])
    with pytest.raises(ScopeError):resolve([op('status',status='estimated')],[pin])


def test_typed_country_append_can_use_the_widget_behind_a_selected_cell():
    pin=SELECTION[0]|dict(kind='cell',row_ids=['saved-row'],column='value',keys={'geo':'CZ','period':'2018'})
    assert resolve([op('append',geo='DE')],[pin]).operations[0].geo=='DE'


@pytest.mark.parametrize('values',[dict(period_from='2016',period_to=None),dict(period_from=None,period_to='2019')])
def test_partial_period_plan_keeps_the_unchanged_endpoint_for_binding(values):
    value=resolve([op('filter_period',**values)]).operations[0]
    assert value.kind=='filter_period'
    assert value.period_from==values['period_from'] and value.period_to==values['period_to']
