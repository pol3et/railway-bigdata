import asyncio
from types import SimpleNamespace

import pytest

from railway_engine.runtime.routing.model import select, RoutingFacts
from railway_engine.runtime.loop.ports import TurnFailure
from tests.engine.RR.test_model_routing import registry, RoutePorts


class Turn:
    def __init__(self): self.models=[];self.elapsed_ms=0;self.tools=[]
    def tool(self,name): self.tools.append(name);return len(self.tools)
    def tool_result(self,*args): pass


class ObservedPorts(RoutePorts):
    def __init__(self,value,turn,**kwargs):
        super().__init__(value,**kwargs);self.turn=turn
    async def planning_context(self,context): return SimpleNamespace(lookup_sha256='c'*64)
    async def complete(self,*args,**kwargs):
        self.turn.models.append({'attempt_id':'00000000-0000-0000-0000-000000000011'})
        self.turn.elapsed_ms=12
        return await super().complete(*args,**kwargs)


@pytest.mark.parametrize('valid',[True,False])
def test_route_observation_keeps_receipt_on_valid_and_invalid_output(valid):
    turn=Turn();observation=SimpleNamespace(record=dict(phases=[],lookups=[],pins={}))
    args=dict(skill_id='capabilities' if valid else 'foreign',second_choice=None,
              lookups=[dict(text='Hungary',kind='geo')])
    ports=ObservedPorts(args,turn);reg=registry()
    async def run():
        return await select(dict(message=dict(text='question'),selection=[],answer_to=None),ports=ports,
            context={},registry=reg,facts=RoutingFacts(),turn=turn,observation=observation)
    if valid: asyncio.run(run())
    else:
        with pytest.raises(TurnFailure): asyncio.run(run())
    assert len(observation.record['phases'])==1
    phase=observation.record['phases'][0]
    assert phase['phase']=='route' and phase['cost_micro_usd']==7 and phase['elapsed_ms']==12
    assert phase['model_attempt_id']==turn.models[0]['attempt_id']
    assert phase['accepted'] is valid
    assert phase['lookup_sha256']=='c'*64 and phase['rule_digest']==reg.digest
    assert bool(observation.record['lookups']) is valid


def test_rejected_provider_receipt_keeps_known_phase_cost():
    turn=Turn();observation=SimpleNamespace(record=dict(phases=[],lookups=[],pins={}))
    class Rejected(ObservedPorts):
        async def complete(self,*args,**kwargs):
            await super().complete(*args,**kwargs)
            raise TurnFailure('INVALID_MODEL_OUTPUT','The provider result is invalid.',
                model_attempt_id=turn.models[-1]['attempt_id'],model_cost=dict(reserved=40,settled=7))
    ports=Rejected({},turn)
    with pytest.raises(TurnFailure):
        asyncio.run(select(dict(message=dict(text='question'),selection=[],answer_to=None),ports=ports,
            context={},registry=registry(),facts=RoutingFacts(),turn=turn,observation=observation))
    assert observation.record['phases'][0]['cost_micro_usd']==7
    assert observation.record['phases'][0]['accepted'] is False


def test_normalized_route_records_the_change_and_never_offers_a_self_switch():
    import json
    turn=Turn();observation=SimpleNamespace(record=dict(phases=[],lookups=[],pins={},checks=[]))
    ports=ObservedPorts(dict(skill_id='statistics',second_choice='statistics',lookups=[]),turn)
    result=asyncio.run(select(dict(message=dict(text='question'),selection=[],answer_to=None),
        ports=ports,context={},registry=registry(),facts=RoutingFacts(evidence=frozenset({'statistics'})),
        turn=turn,observation=observation))
    assert result.selection.shortlist==('statistics',) and result.second_choice is None
    assert ports.records==[('route_decision',dict(skill_id='statistics',second_choice=None,lookups=[]))]
    change=observation.record['checks'][0]
    assert change['id']=='route.normalization' and change['passed'] is True
    assert json.loads(change['reason'])==dict(field='second_choice',code='REDUNDANT_SECOND_CHOICE',
                                             original='statistics',normalized=None)
    assert observation.record['phases'][0]['accepted'] is True
