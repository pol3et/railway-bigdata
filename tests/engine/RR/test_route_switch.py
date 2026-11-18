from dataclasses import replace
import pytest

from railway_engine.runtime.loop.ports import TurnFailure
from tests.engine.RR.test_model_routing import registry, routing


def decision():
    api=routing();reg=registry()
    from railway_engine.skills.selection import Selection
    selection=Selection(reg.skills['statistics'],reg.digest,'statistics','model','route_decision',
                        shortlist=('statistics','capabilities'))
    return reg,api.RouteResult(selection,'capabilities',{},[])


def test_switch_is_exact_recorded_second_choice_and_retains_primary():
    api=routing();reg,result=decision()
    second=api.switch_selection(result,'capabilities',registry=reg,facts=api.RoutingFacts())
    assert second.skill.id=='capabilities' and second.chain_index==1
    assert second.entry()['shortlist']==['statistics','capabilities']
    assert result.selection.skill.id=='statistics' and result.selection.chain_index==0
    with pytest.raises(TurnFailure):
        api.switch_selection(replace(result,selection=second),'capabilities',registry=reg,facts=api.RoutingFacts())


@pytest.mark.parametrize('target',['widget-edit','refusal','statistics'])
def test_no_unrecorded_destination(target):
    api=routing();reg,result=decision()
    with pytest.raises(TurnFailure):
        api.switch_selection(result,target,registry=reg,facts=api.RoutingFacts())


def test_no_switch_with_missing_second_choice_or_changed_registry():
    api=routing();reg,result=decision()
    with pytest.raises(TurnFailure):
        api.switch_selection(replace(result,second_choice=None),'capabilities',registry=reg,facts=api.RoutingFacts())
    with pytest.raises(TurnFailure):
        api.switch_selection(result,'capabilities',registry=replace(reg,digest='f'*64),facts=api.RoutingFacts())


def test_switch_rechecks_structural_requirements():
    api=routing();reg,result=decision()
    result=replace(result,second_choice='widget-edit',selection=replace(result.selection,shortlist=('statistics','widget-edit')))
    with pytest.raises(TurnFailure):
        api.switch_selection(result,'widget-edit',registry=reg,facts=api.RoutingFacts())
