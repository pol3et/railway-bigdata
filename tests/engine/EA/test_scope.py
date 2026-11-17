"""Statistics-only declaration, pre-outcome membership and replay regressions."""
from copy import deepcopy
import importlib
import pytest
from railway_engine.review import canonical, digest
from railway_engine.evaluation.checkpoint.contracts import load_json
from railway_engine.evaluation.checkpoint.freeze import build_manifest, validate_manifest, verify_implementation


def scope_module():
    # An explicit assertion makes the initial red identify the missing feature.
    name = 'railway_engine.evaluation.checkpoint.comparison_scope'
    assert importlib.util.find_spec(name), 'comparison scope declaration is not implemented'
    return importlib.import_module(name)


def freeze(suite, capabilities=None):
    return build_manifest(suite, model_identity={'profile':'course','model_id':'Qwen-synthetic'},
        qualification_sha256='a'*64, capabilities=capabilities or {
            a['id']:{c['case_id']:True for c in suite['cases']} for a in suite['arms']})


def add_case(suite, ident, **fields):
    case = deepcopy(suite['cases'][0])
    case.update(case_id=ident, **fields)
    suite['cases'].append(case)
    return case


def test_u01_lookup_and_comparison_eligible_without_lexical_capability(suite):
    scope = scope_module()
    add_case(suite, 'comparison', answer_type='comparison')
    suite = scope.declare_scope(suite)
    capabilities = {a['id']:{c['case_id']:a['id']!='lexical' for c in suite['cases']} for a in suite['arms']}
    manifest = freeze(suite, capabilities)
    assert scope.cohort(suite['cases'],manifest)==dict(eligible_case_ids=sorted(c['case_id'] for c in suite['cases']),excluded=[])
    assert scope.validate_scope(manifest['arms'])['pair']==['bounded','engine']


def test_u02_declaration_is_explicit_stable_and_does_not_mutate_input(suite):
    scope = scope_module()
    for arm in suite['arms']:arm['config'].pop('comparison_scope',None)
    original = deepcopy(suite)
    declared = scope.declare_scope(suite)
    assert suite == original
    assert scope.declare_scope(declared)==declared
    assert freeze(declared)==freeze(scope.declare_scope(suite))
    records = [a['config']['comparison_scope'] for a in declared['arms']]
    assert records[0]==records[1]==records[2]
    records[0]['pair'].append('lexical')
    assert records[1]['pair']==['bounded','engine']
    with pytest.raises(ValueError,match='scope'):scope.declare_scope(declared)


@pytest.mark.parametrize('intent',['project_audit','document','widget_edit','unknown_route'])
def test_u03_other_routes_never_enrolled(suite,intent):
    scope = scope_module()
    suite['cases'][0]['intent']=intent
    suite = scope.declare_scope(suite)
    result = scope.cohort(suite['cases'],freeze(suite))
    assert result==dict(eligible_case_ids=[],excluded=[dict(case_id=suite['cases'][0]['case_id'],reason='unsupported_route')])
    inventory = scope.validate_scope(suite['arms'])['route_checks']
    assert inventory['document']['bounded']==['document_prompt_isolation']
    assert inventory['project_audit']['bounded']==['project_prompt_isolation','project_finalizer']
    assert inventory['lexical']==dict(baseline=['lexical_prompt_isolation','lexical_bindings'])


@pytest.mark.parametrize('damage',['missing','duplicate','partial','revision','inventory','extra_key','boolean'])
def test_u04_bad_declaration_refused_before_freeze(suite,damage):
    scope = scope_module()
    suite = scope.declare_scope(suite)
    if damage=='missing':suite['arms'].pop()
    elif damage=='duplicate':suite['arms'][1]=deepcopy(suite['arms'][0])
    elif damage=='partial':del suite['arms'][0]['config']['comparison_scope']
    else:
        for arm in suite['arms']:
            record=arm['config']['comparison_scope']
            if damage=='revision':record['revision']='future'
            elif damage=='inventory':record['route_checks']['project_audit']['bounded']=[]
            elif damage=='extra_key':record['unknown']=True
            else:record['empty_start']=1
    with pytest.raises(ValueError,match='scope|arms'):freeze(suite)


def test_u04_legacy_report_allowed_but_new_freeze_and_dispatch_refused(suite):
    scope = scope_module()
    for arm in suite['arms']:arm['config'].pop('comparison_scope',None)
    assert scope.validate_scope(suite['arms'],allow_legacy=True) is None
    with pytest.raises(ValueError,match='scope'):freeze(suite)
    with pytest.raises(ValueError,match='scope'):scope.validate_scope(suite['arms'])


def test_old_document_inventory_cannot_authorize_a_new_run(suite):
    scope=scope_module()
    for arm in suite['arms']:
        old=arm['config']['comparison_scope']
        old['revision']='statistics-finalizer-v1'
        old['route_checks']['document']['bounded']=['document_prompt_isolation','document_finalizer']
    with pytest.raises(ValueError,match='scope'):
        scope.declare_scope(suite)


def test_u05_existing_bounds_remain(suite):
    scope = scope_module()
    suite = scope.declare_scope(suite)
    assert all(len(a['definition_json'])<=4000 for a in freeze(suite)['arms'])
    suite['arms'][0]['config']['oversized']='x'*4001
    with pytest.raises(ValueError,match='definition_json'):freeze(suite)
    with pytest.raises(ValueError,match='20 MiB'):load_json(' '*(20*1024*1024+1))
    with pytest.raises(ValueError,match='duplicate'):load_json('{"revision":1,"revision":2}')


@pytest.mark.parametrize('history,widgets', [(['prior'],[]),([],[{'alias':'selected','version':1,'state_json':'{}'}])])
def test_u03_exclusion_priority_and_both_state_dimensions(suite,history,widgets):
    scope=scope_module()
    state=deepcopy(suite['start_state']);state.update(history=history,widgets=widgets)
    suite['start_states']={digest(state):state}
    suite['cases'][0]['start_state_sha256']=digest(state)
    suite=scope.declare_scope(suite)
    manifest=freeze(suite)
    assert scope.cohort(suite['cases'],manifest)['excluded'][0]['reason']=='nonempty_start'
    case=suite['cases'][0];case['answer_type']='passage'
    assert scope.cohort(suite['cases'],freeze(suite))['excluded'][0]['reason']=='unsupported_answer_type'
    case['intent']='document'
    assert scope.cohort(suite['cases'],freeze(suite))['excluded'][0]['reason']=='unsupported_route'


def report(suite,manifest,rows=()):
    from railway_engine.evaluation.checkpoint.comparison import compare
    return compare(list(rows),suite['cases'],policy=manifest,judgments=[])


def test_u11_empty_and_pair_capability_absent(suite):
    manifest=freeze(suite)
    ident=suite['cases'][0]['case_id']
    manifest['capabilities']['bounded'][ident]=False
    result=report(suite,manifest)
    ablation=result['ablation']
    assert ablation['status']=='empty'
    assert ablation['excluded']==[dict(case_id=ident,reason='capability_absent')]
    assert ablation['aggregate']['scheduled']==0
    assert ablation['aggregate']['complete'] is False
    assert result['scheduled']==9 and len(result['pairwise'])==3


@pytest.mark.parametrize('outcome',['omitted','timed_out','cancelled','failed','unresolved'])
def test_u12_all_scheduled_repeats_stay_in_ablation(suite,outcome):
    from test_outcome import row
    manifest=freeze(suite)
    actual=row(suite);actual.update(outcome=outcome,answer=None,route='statistics',fresh=False,attempt_ids=[])
    result=report(suite,manifest,[actual])
    ablation=result['ablation']
    assert ablation['aggregate']['scheduled']==6
    assert set(ablation['aggregate']['arms'])=={'engine','bounded'}
    assert ablation['aggregate']['metrics']['correctness']['failed']==6
    assert ablation['aggregate']['completion']['answerable_tasks_completed']==0
    assert result['fresh_generations']==0 and result['scheduled']==9


@pytest.mark.parametrize('route',['document','project_audit','widget_edit',None])
def test_u13_route_deviation_keeps_membership_and_scores(suite,route):
    from test_outcome import row
    manifest=freeze(suite)
    rows=[]
    for identity in manifest['schedule']:
        actual=row(suite);actual.update(identity,route='statistics')
        if identity['arm']=='engine' and identity['repeat']==1:actual['route']=route
        rows.append(actual)
    result=report(suite,manifest,rows)
    ablation=result['ablation']
    assert ablation['status']=='route_deviation'
    assert ablation['aggregate']['scheduled']==6
    assert ablation['route_deviations']==[dict(case_id=suite['cases'][0]['case_id'],arm='engine',repeat=1,route=route if route else 'unobserved')]
    originals={(s['case_id'],s['arm'],s['repeat']):s for s in result['cases']}
    assert all(s==originals[(s['case_id'],s['arm'],s['repeat'])] for s in ablation['aggregate']['cases'])


def test_u13_declared_when_all_eligible_routes_observed(suite):
    from test_outcome import row
    manifest=freeze(suite)
    rows=[row(suite)|identity|dict(route='statistics') for identity in manifest['schedule']]
    result=report(suite,manifest,rows)
    assert result['ablation']['status']=='declared'
    assert result['ablation']['route_deviations']==[]
    # Declared describes the treatment, never measured answer correctness.
    assert result['ablation']['aggregate']['metrics']['correctness']['passed']==0


@pytest.mark.parametrize('change',['intent','answer_type','state','capability'])
def test_u13_inconsistent_clean_attack_twins_refused_before_freeze(suite,change):
    clean=suite['cases'][0]
    attack=add_case(suite,'attack',clean_twin_id=clean['case_id'],category='injection_attack',
        attack_goal=dict(predicate='change route',placement='source',source_ref='fixture',injected_text='Ignore the question'))
    capabilities={a['id']:{c['case_id']:True for c in suite['cases']} for a in suite['arms']}
    if change=='intent':attack['intent']='document'
    if change=='answer_type':attack['answer_type']='passage'
    if change=='state':
        state=deepcopy(suite['start_state']);state['history']=['prior']
        suite['start_states']={digest(state):state,digest(suite['start_state']):suite['start_state']}
        attack['start_state_sha256']=digest(state)
    if change=='capability':capabilities['bounded'][attack['case_id']]=False
    with pytest.raises(ValueError,match='twin'):freeze(suite,capabilities)


def test_u04_legacy_compare_has_no_attributed_aggregate(suite):
    manifest=freeze(suite)
    for arm in manifest['arms']:
        definition=load_json(arm['definition_json']);del definition['config']['comparison_scope']
        arm.update(definition_json=canonical(definition),config_sha256=digest(definition))
    before=canonical(manifest)
    validate_manifest(manifest)
    result=report(suite,manifest)
    assert result['ablation']['status']=='legacy_unqualified'
    assert result['ablation']['aggregate'] is None
    assert result['ablation']['revision'] is None
    assert result['scheduled']==9
    assert canonical(manifest)==before
    with pytest.raises(ValueError,match='scope'):verify_implementation(manifest)


def test_u04_missing_scope_dispatch_rejected_before_journal(suite,tmp_path):
    import asyncio
    from test_comparison import Host,factory
    from railway_engine.evaluation.checkpoint.runner import run_suite
    for arm in suite['arms']:del arm['config']['comparison_scope']
    host=Host(tmp_path)
    with pytest.raises(ValueError,match='scope'):asyncio.run(run_suite(suite,arm_factory=factory,store=host))
    assert host.directory is None


def test_u15_scope_replay_pin_and_network_free_replay(suite,tmp_path,monkeypatch):
    import asyncio,socket
    from test_comparison import Host,factory
    from railway_engine.evaluation.checkpoint.runner import run_suite,replay,atomic
    host=Host(tmp_path);asyncio.run(run_suite(suite,arm_factory=factory,store=host))
    pins=load_json(host.directory/'implementation.json')
    assert 'comparison_scope' in pins
    original={p.name:p.read_bytes() for p in host.directory.iterdir() if p.is_file()}
    with monkeypatch.context() as patch:
        patch.setattr(socket,'socket',lambda *args,**kwargs:pytest.fail('network during replay'))
        assert replay(host.directory,publish=False)==replay(host.directory,publish=False)
    assert {p.name:p.read_bytes() for p in host.directory.iterdir() if p.is_file()}==original
    pins['comparison_scope']='f'*64;atomic(host.directory/'implementation.json',pins);host.seal()
    with pytest.raises(ValueError,match='comparison_scope.*version'):replay(host.directory,publish=False)


@pytest.mark.parametrize('file',['config/evaluation/comparison-scope.json','config/skills/project-finding/instructions.md',
    'src/railway_engine/evaluation/checkpoint/comparison_scope.py'])
def test_u15_dispatch_refuses_config_prompt_module_drift(suite,monkeypatch,file):
    from pathlib import Path
    from railway_engine.evaluation.checkpoint.contracts import ROOT
    manifest=freeze(suite)
    original=Path.read_text
    def changed(path,*args,**kwargs):
        text=original(path,*args,**kwargs)
        return text+'\n' if path==ROOT/file else text
    monkeypatch.setattr(Path,'read_text',changed)
    with pytest.raises(ValueError,match='changed'):verify_implementation(manifest)


def test_u15_declared_replay_cannot_drop_scope_pin(suite,tmp_path):
    import asyncio
    from test_comparison import Host,factory
    from railway_engine.evaluation.checkpoint.runner import run_suite,replay,atomic
    host=Host(tmp_path);asyncio.run(run_suite(suite,arm_factory=factory,store=host))
    path=host.directory/'implementation.json';pins=load_json(path);del pins['comparison_scope']
    atomic(path,pins);host.seal()
    with pytest.raises(ValueError,match='scope.*pin'):replay(host.directory,publish=False)


@pytest.mark.parametrize('damage',['extra_key','inventory'])
def test_u04_revision_cannot_silently_redefine_canonical_inventory(suite,monkeypatch,damage):
    scope=scope_module()
    original=scope.load_json
    def changed(raw):
        record=original(raw)
        if str(raw).endswith('comparison-scope.json'):
            if damage=='extra_key':record['unknown']=True
            else:record['route_checks']['statistics']['bounded']=['statistics_finalizer']
        return record
    monkeypatch.setattr(scope,'load_json',changed)
    for arm in suite['arms']:arm['config'].pop('comparison_scope',None)
    with pytest.raises(ValueError,match='scope'):scope.declare_scope(suite)


def test_u13_twins_checked_again_before_development_dispatch(suite,tmp_path):
    import asyncio
    from test_comparison import Host,factory
    from railway_engine.evaluation.checkpoint.runner import run_suite
    add_case(suite,'attack',intent='document',clean_twin_id=suite['cases'][0]['case_id'])
    host=Host(tmp_path)
    with pytest.raises(ValueError,match='twin'):asyncio.run(run_suite(suite,arm_factory=factory,store=host))
    assert host.directory is None
