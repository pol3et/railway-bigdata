"""Changing parsing to keyword extraction must fail these full-consumption cases."""
import importlib
import pytest

SELECTION = [dict(kind='widget', widget_id='00000000-0000-0000-0000-000000000001', version=1,
    render_hash='a'*64, row_ids=[], keys={}, column=None, range=None, passage_id=None, char_span=None)]

def resolve(text, selection=SELECTION):
    assert importlib.util.find_spec('railway_engine.runtime.routing.edit_request'), 'Trusted edit slots are missing'
    return importlib.import_module('railway_engine.runtime.routing.edit_request').resolve_edit_request(text, selection=selection)


def test_design_sentence_and_dependencies():
    slots = resolve('Please index both to 2010, add the EU average, and show which years are estimates.')
    assert [o.kind for o in slots.operations] == ['index', 'append', 'status']
    assert slots.operations[0].base_period == '2010'
    assert slots.operations[0].scale == '100'
    assert slots.operations[1].geo is None
    assert slots.operations[1].depends_on == (slots.operations[0].id,)
    assert slots.operations[2].status == 'estimated'

@pytest.mark.parametrize('text,base,scale', [('Index it to 2010', '2010','100'),
    ('index to 2010 = 100.0', '2010','100.0'), ('Could you please index both to 2010-Q2 = 1?', '2010-Q2','1')])
def test_exact_base_and_decimal(text, base, scale):
    op = resolve(text).operations[0]
    assert (op.base_period, op.scale) == (base, scale)

@pytest.mark.parametrize('text', ['index to', 'index to 2010 secretly', 'do not index to 2010',
    'index to 2010 or 2011', 'index to 2010 = 0', 'index to 2010 = -2'])
def test_no_partial_clause_interpretation(text):
    slots = resolve(text)
    assert all(o.kind == 'unsupported' for o in slots.operations)

@pytest.mark.parametrize('text,code', [('', 'REQUEST_SCOPE_UNRESOLVED'), ('x'*2001,'REQUEST_SCOPE_TOO_LARGE'),
    (';'.join(['show estimates']*9),'REQUEST_SCOPE_TOO_LARGE'),
    ('index to 2010 and index to 2011','REQUEST_SCOPE_AMBIGUOUS')])
def test_unresolvable(text, code):
    from railway_engine.runtime.routing.statistics import ScopeError
    with pytest.raises(ScopeError) as error: resolve(text)
    assert error.value.code == code


def test_independent_unsupported_and_duplicates():
    slots = resolve('index to 2010; show it per capita; index to 2010')
    assert [o.kind for o in slots.operations] == ['index','unsupported']
    assert slots.operations[1].request_span == 'show it per capita'

@pytest.mark.parametrize('field,value', [('row_ids',['a']),('keys',{'geo':'HU'}),('column','value'),('kind','mark')])
def test_whole_widget_only(field,value):
    from railway_engine.runtime.routing.statistics import ScopeError
    with pytest.raises(ScopeError): resolve('index to 2010', [SELECTION[0] | {field:value}])

@pytest.mark.parametrize('selection', [[],[SELECTION[0],SELECTION[0]],[{}]])
def test_exactly_one_complete_selection(selection):
    from railway_engine.runtime.routing.statistics import ScopeError
    with pytest.raises(ScopeError): resolve('index to 2010',selection)
