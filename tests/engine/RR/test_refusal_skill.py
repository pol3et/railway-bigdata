from railway_engine.skills.registry import load_registry
from railway_engine.skills.run import SkillRun
from railway_engine.skills.selection import Selection


def test_refusal_is_an_instructed_planning_skill_with_checked_alternatives():
    registry=load_registry()
    skill=registry.skills['refusal']
    assert skill.manifest['schema_version']=='skill/2'
    assert skill.operations==()
    assert skill.manifest['requires']['model']==['forced_plan']
    assert skill.instructions and 'held' in skill.instructions
    run=SkillRun(Selection(skill,registry.digest,'unavailable','model','route_decision',shortlist=('refusal',)))
    definitions={item['name']:item for item in run.definitions()}
    assert set(definitions)=={'catalogue_coverage','decline','report_not_held'}
    assert definitions['report_not_held']['strict'] is True
    assert 'answerable_ask' in definitions['report_not_held']['parameters']['required']
    assert definitions['decline']['strict'] is True
    assert definitions['decline']['parameters']['properties']['alternatives']['minItems']==0
    assert run.phase_role('plan')=='analyst'
