from copy import deepcopy

import pytest

from railway_engine.ask.compile import CompileError, apply_patch
from .fixtures import Q2, ask, snapshot
from .safeguard_fixtures import compile_value, endpoint
from .test_safeguards import violations


def test_patch_dialect_merges_objects_replaces_arrays_and_keeps_null():
    original = ask()
    patched = apply_patch(original, {'geo_set':None,'period':{'to':'2014'},'geos':[]})
    assert patched['geo_set'] is None and patched['period']['from']=='2010'
    assert patched['geos']==[] and original['geos']


def test_repairs_need_values_in_each_requested_output_not_unrelated_native_cells():
    data, value = snapshot(), ask()
    value['geos']=[value['geos'][0]]
    value['outputs']=[{'show':'step','step':0}]
    # Every earlier period is a zero denominator; 2015 remains missing.
    for year in range(2010,2015): endpoint(data,'HU',str(year),value_num='0')
    plan = compile_value(value,data)
    assert plan.coverage['observed']>0
    for violation in plan.violations:
        for option in violation['fix_options']:
            patched=apply_patch(value,option['patch'])
            assert not any(s['op']=='change.pct' for s in patched['steps'])


def test_repair_compilation_is_bounded_and_options_are_unique(monkeypatch):
    import importlib
    compiler=importlib.import_module('railway_engine.ask.compile')
    original=compiler._repairs
    generated=[]
    def many(*args):
        if args[0]=='common_period':
            for i in range(1000):
                generated.append(i)
                yield str(i), {'steps':[{'op':'select_point','period':str(1000+i)}],
                               'outputs':[{'show':'step','step':0}]}
        else: yield from original(*args)
    monkeypatch.setattr(compiler,'_repairs',many)
    plan=compile_value()
    assert len(generated)<=32
    for v in plan.violations:
        assert len(v['fix_options'])<=4
        assert len({o['id'] for o in v['fix_options']})==len(v['fix_options'])


def test_safe_auto_fix_records_a_distinct_compiled_alternative():
    value=ask(2); value['period']['from']='2009'
    plan=compile_value(value,question=Q2+' 2009',auto_repair=True)
    assumption=next(a for a in plan.assumptions if a['code']=='PERIOD_CLAMPED_TO_HELD')
    assert assumption['material'] and assumption['alternative']
    alternative=compile_value(apply_patch(plan.ask,assumption['alternative']),question=Q2+' 2009')
    assert alternative.sha256 != plan.sha256
    assert not any(v['severity']=='block' for v in alternative.violations)


def test_safe_fix_without_a_distinct_usable_alternative_is_downgraded(monkeypatch):
    import importlib
    compiler=importlib.import_module('railway_engine.ask.compile')
    original=compiler._repairs
    def only_fix(generator,*args):
        if generator=='clamp_period': yield from original(generator,*args)
    monkeypatch.setattr(compiler,'_repairs',only_fix)
    value=ask(2); value['period']['from']='2009'
    with pytest.raises(CompileError) as exc:
        compile_value(value,question=Q2+' 2009',auto_repair=True)
    options=[o for v in exc.value.violations for o in v['fix_options']]
    assert options and not any(o['safe'] for o in options)


def test_invalid_undo_is_retained_with_compiled_recovery_choices():
    value=ask(); value['geos']=[value['geos'][0]]
    plan=compile_value(value)
    correction=next(c for c in plan.corrections if c['id']=='HU')
    assert correction['undo']=={'geos':[]}
    assert correction['validation']=='needs_question'
    assert 2<=len(correction['recovery_options'])<=4
    for option in correction['recovery_options']:
        recovered=compile_value(apply_patch(value,option['patch']))
        assert recovered.coverage['observed']>0


def test_forged_repair_defaults_never_bypass_geography_provenance():
    value=ask(); value['geos'][0]['from']={'default':'repair.P-GEO-1'}
    assert any(v['rule']=='P-ENT-1' for v in violations(value))
    value['measures'][0]['from']={'default':'repair.P-GEO-1'}
    assert any(v['rule']=='P-ENT-1' and v['path']=='/measures/0' for v in violations(value))


def test_every_repair_patch_validates_against_the_existing_patch_contract():
    from railway_engine.calculations.contracts import validator
    from .test_forbidden_totals import total_ask
    from .safeguard_fixtures import two_sources
    schema=validator('schema/ask.schema.json#/$defs/Patch')
    for value, question in ((ask(),None),(two_sources(),None),(total_ask(),Q2)):
        for violation in violations(value,**({'question':question} if question else {})):
            for option in violation['fix_options']:
                schema.validate(option['patch'])


def test_native_only_invalid_undo_retains_two_distinct_recovery_options():
    value=ask(); value['geos']=[value['geos'][0]]
    value.update(steps=[],outputs=[{'show':'series'}])
    correction=compile_value(value).corrections[0]
    assert correction['validation']=='needs_question'
    assert 2<=len(correction['recovery_options'])<=4
    assert len({o['pipeline_sha256'] for o in correction['recovery_options']})==len(correction['recovery_options'])


def test_single_period_native_undo_has_two_compiled_choices():
    value=ask(); value['geos']=[value['geos'][0]]
    value['period'].update({'from':'2014','to':'2014'})
    value.update(steps=[],outputs=[{'show':'series'}])
    correction=compile_value(value).corrections[0]
    assert correction['validation']=='needs_question'
    assert 2<=len(correction['recovery_options'])<=4
    for option in correction['recovery_options']:
        compile_value(apply_patch(value,option['patch']))


def test_repair_generators_cannot_spend_unbounded_work_on_duplicate_patches(monkeypatch):
    import importlib
    compiler=importlib.import_module('railway_engine.ask.compile')
    original=compiler._repairs
    seen=[]
    def repeated(generator,*args):
        if generator=='common_period':
            for i in range(1000):
                seen.append(i)
                yield 'Duplicate', {'steps':[], 'outputs':[{'show':'series'}]}
        else: yield from original(generator,*args)
    monkeypatch.setattr(compiler,'_repairs',repeated)
    compile_value()
    assert len(seen)<=32


def test_all_offered_repairs_have_executable_native_inputs():
    from railway_engine.ask.execute import _native
    from railway_engine.calculations.core import _check_source
    value,data=ask(),snapshot()
    value['steps']=[{'op':'rescale.index_base','base_period':'2010'}]
    endpoint(data,'HU','2010',value_num=None)
    options=[o for v in violations(value,data) for o in v['fix_options']]
    assert options
    for option in options:
        plan=compile_value(apply_patch(value,option['patch']),data)
        for source in plan.sources: _check_source(_native(plan,data,source))


def test_nearest_quarterly_base_uses_quarter_distance_and_earlier_tie_break():
    value,data=ask(),snapshot()
    mid=next(m['id'] for m in data['metrics'] if m['metric_key']=='rail.passengers')
    binding=next(b for b in data['bindings'] if b['metric_id']==mid and b['frequency']=='A' and b['binding_key'].startswith('eurostat.'))
    data['bindings']=[binding]; binding['frequency']='Q'
    for policy in data['policies']:
        if policy['metric_id']==mid: policy['scope']['primary_classes']['Q']=binding['comparability_class']
    for rule in data['rules']:
        if rule['binding_id']==binding['id']: rule['conditions']['frequency']='Q'
    data['series']=[s for s in data['series'] if s['dataset_id']==binding['dataset_id']]
    for series in data['series']: series['frequency']='Q'
    ids={s['id'] for s in data['series']}
    data['observations']=[o for o in data['observations'] if o['series_id'] in ids and o['period_key'] in ('2010','2011','2012','2013')]
    for row in data['observations']: row['period_key']='2010-Q'+str(int(row['period_key'])-2009)
    endpoint(data,'HU','2010-Q3',value_num='0')
    value['frequency']={'value':'Q','origin':{'heard':'quarterly'}}
    value['period'].update({'from':'2010-Q1','to':'2010-Q4'})
    value['steps']=[{'op':'rescale.index_base','base_period':'2010-Q3'}]
    options=[o for v in violations(value,data,question='passengers in hungurary in 2010-2015 vs austria quarterly')
             for o in v['fix_options'] if o['generator']=='common_endpoints']
    assert options and options[0]['patch']['steps'][0]['base_period']=='2010-Q2'
