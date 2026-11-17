from copy import deepcopy
import pytest
from railway_engine.ask.compile import compile_ask, CompileError, apply_patch
from railway_engine.ask.catalogue import ReferenceData
from .fixtures import ask, snapshot, Q1, Q2, TERRITORIES

def compile(value=None, question=Q1, **kw):
    return compile_ask(value or ask(), snapshot(), question=question,
                       reference=ReferenceData(territories=TERRITORIES), **kw)

def test_demo_one_hash_and_gaps():
    p = compile()
    assert p.sha256 == compile().sha256
    assert p.geos == ('HU', 'AT')
    assert len(p.expected_cells) == 12
    assert p.coverage['observed'] == 11
    assert 'Hungary' in p.understood_as and 'Austria' in p.understood_as
    assert p.corrections[0]['heard'] == 'hungurary'
    assert 'P-MISS-1' in [v['rule'] for v in p.violations]
    assert any(v['fix_options'] for v in p.violations)
    for v in p.violations:
        for fix in v['fix_options']:
            compiled = compile(apply_patch(ask(), fix['patch']))
            assert compiled.coverage['observed'] > 0

def test_demo_two_expands_reporting_set_without_aggregate():
    p = compile(ask(2), Q2)
    assert len(p.geos) == 32
    assert 'EU27_2020' not in p.geos
    assert p.highlight == ('AT',)
    assert p.set_proof['excluded'] == ['BE', 'ME', 'UK']

def test_free_composition_types():
    a = ask(); a['steps'] += [{'op':'rank','order':'desc'}, {'op':'top_n','n':1}]
    a['outputs'] = [{'show':'step','step':2}]
    assert compile(a).step_types == ('cross_section','table','table')
    a['steps'] = [{'op':'rank','order':'desc'}]
    with pytest.raises(CompileError, match='STEP_TYPE'): compile(a)

@pytest.mark.parametrize('path', ['root','step','entity'])
def test_no_measured_value_channel(path):
    a = ask()
    target = a if path == 'root' else a['steps'][0] if path == 'step' else a['geos'][0]
    target['measured_value'] = '123'
    with pytest.raises(CompileError, match='ASK_SCHEMA'): compile(a)

def test_origins_and_not_held_collision():
    a = ask(); a['geos'][0]['from'] = {'heard':'invented'}
    with pytest.raises(CompileError, match='P-ENT-1'): compile(a)
    a = ask(); a['geos'][1]['from'] = {'heard':'Australia'}
    with pytest.raises(CompileError, match='P-ENT-2'): compile(a, Q1 + ' Australia')

def test_safe_period_clamp_is_stated():
    a = ask(2); a['period']['from'] = '2009'; a['period']['origin'] = {'heard':'2009-2025'}
    a['geo_set'] = None
    a['geos'] = [{'id':'AT','from':{'heard':'AT'}}]
    p = compile(a, Q2 + ' 2009-2025', auto_repair=True)
    assert p.period_from == '2010'
    assert p.period_to == '2025'
    assert any(x['code'] == 'PERIOD_CLAMPED_TO_HELD' for x in p.assumptions)

def test_unknown_id_options_compile():
    a = ask(); a['measures'][0]['metric'] = 'unknown'
    with pytest.raises(CompileError) as exc: compile(a)
    options = [f for v in exc.value.violations for f in v['fix_options']]
    assert options
    for option in options: compile(apply_patch(a, option['patch']))

def test_correction_undo_keeps_a_recovery_question_when_it_leaves_no_scope():
    a=ask(); a['geos']=a['geos'][:1]
    p=compile(a)
    correction = p.corrections[0]
    assert correction['undo'] == {'geos': []}
    assert correction['validation'] == 'needs_question'
    assert 2 <= len(correction['recovery_options']) <= 4

def test_uncompilable_assumption_alternative_is_not_offered():
    a=ask()
    a['assumptions']=[{'code':'CHOICE','text':'Requested alternative','material':False,
                       'alternative':{'geos':[]}}]
    p=compile(a)
    assert p.assumptions[0]['alternative'] is None
