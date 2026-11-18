"""W3-1 replaces selection-dependent widget switching with the recorded choice."""
import pytest
from jsonschema import Draft202012Validator

from railway_engine.ask.wire import plan_tools
from railway_engine.models.gateway import validate_tool_result


@pytest.mark.parametrize('target',['capabilities','refusal','widget-edit','statistics'])
def test_wrong_skill_schema_is_exactly_the_recorded_second_choice(target):
    tools=plan_tools(phase='plan',second_choice=target)
    definition=next(t for t in tools if t['name']=='wrong_skill')
    assert definition['strict'] is True
    assert definition['parameters']['properties']['skill_id']['enum']==[target]
    assert Draft202012Validator(definition['parameters']).is_valid({'skill_id':target})
    validate_tool_result(dict(tool_call=dict(name='wrong_skill',arguments=dict(skill_id=target))),tools,'required',None)
    with pytest.raises(ValueError):
        validate_tool_result(dict(tool_call=dict(name='wrong_skill',arguments=dict(skill_id='foreign'))),tools,'required',None)


@pytest.mark.parametrize('phase',['lookup','plan','repair'])
def test_no_recorded_second_choice_means_no_switch_tool(phase):
    assert 'wrong_skill' not in {t['name'] for t in plan_tools(phase=phase,second_choice=None)}


def test_repair_cannot_reopen_the_switch():
    assert 'wrong_skill' not in {t['name'] for t in plan_tools(phase='repair',second_choice='capabilities')}
