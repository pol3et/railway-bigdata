import asyncio
from copy import deepcopy
from types import SimpleNamespace
import time

import pytest

from railway_engine.models.settings import load_settings
from railway_engine.runtime.loop.ports import Ports, TurnFailure
from railway_engine.runtime.routing.model import route_schema


class Gateway:
    def __init__(self):
        self.settings=load_settings()
        self.routing_qualified=True
        self.planning_qualified=True
        self.profile=SimpleNamespace(capabilities=dict(named_tool_choice=True,tool_calling=True))
        self.calls=[]
    def complete(self,*args,**kwargs):
        self.calls.append((args,kwargs))
        return dict(tool_call=dict(name='route_decision',arguments=dict(skill_id='refusal',second_choice=None,lookups=[])),cost=dict(settled=3))


def ports():
    value=Ports(None,None,None,Gateway(),evidence_url='',workspace_url='',cancel=asyncio.Event(),deadline=time.monotonic()+45)
    value.routing_registry_digest='a'*64
    return value


def test_route_has_router_role_independent_of_executor_limits():
    value=ports()
    tools=[dict(name='route_decision',parameters=route_schema(('refusal',)),strict=True)]
    asyncio.run(value.complete([],tools,dict(agent_run_id='run'),0,phase='route',tool_choice='route_decision'))
    args,kw=value.gateway.calls[0]
    assert args[0]=='router'
    assert kw['prompt_version']=='routing/1:'+'a'*64
    assert kw['max_output_tokens']==2048
    assert kw['tool_choice']=='route_decision'


@pytest.mark.parametrize('damage',['qualification','tool','choice','already_selected'])
def test_routing_cannot_skip_qualification_or_run_after_executor_binding(damage):
    value=ports()
    tool=dict(name='route_decision',parameters=route_schema(('refusal',)),strict=True)
    choice='route_decision'
    if damage=='qualification': value.gateway.routing_qualified=False
    if damage=='tool': tool['name']='final_answer'
    if damage=='choice': choice='required'
    if damage=='already_selected': value.skill_run=SimpleNamespace(limits=dict(model_calls=0),tools=())
    with pytest.raises(TurnFailure):
        asyncio.run(value.complete([],[tool],dict(agent_run_id='run'),0,phase='route',tool_choice=choice))
    assert value.gateway.calls==[]


def test_facts_validate_current_authorized_widget_without_exposing_content():
    from railway_engine.runtime.routing.model import routing_facts
    value=ports()
    async def availability(ctx): return dict(statistics=True,documents=False)
    async def widget(ctx,ident,version):
        assert version is None
        return dict(ok=True,spec=dict(widget_id=ident,version=2,title='POISON'),presentation=dict(render_hash='b'*64))
    value.routing_availability=availability;value.widget=widget
    pin=dict(widget_id='widget',version=2,render_hash='b'*64,kind='widget',title='POISON')
    result=asyncio.run(routing_facts(value,{},dict(selection=[pin])))
    assert result.widgets==({k:pin[k] for k in ('widget_id','version','render_hash','kind')},)
    assert result.evidence==frozenset({'statistics'})
    assert result.model==frozenset({'named_tools','forced_plan'})
    assert result.network==frozenset()
    pin['version']=1
    with pytest.raises(TurnFailure,match='changed'):
        asyncio.run(routing_facts(value,{},dict(selection=[pin])))
