from copy import deepcopy

import pytest

from railway_engine.models.composition import CRITICAL, record_matches, scripted_profile
from railway_engine.models.qualification import GatewayProbe, qualify
from railway_engine.models.transport import build_request
from railway_engine.models import Profile


def test_forced_route_probes_actual_contract_and_pins_schema():
    from railway_engine.runtime.routing import model
    seen=[]
    def probe(case,payload):
        seen.append(payload)
        return dict(tool_call=dict(name='route_decision',arguments=dict(skill_id='statistics',second_choice='refusal',
            lookups=[dict(text='Hungary',kind='geo')])),cost=dict(settled=0))
    profile=scripted_profile()
    record=qualify(profile,probe,cases=['forced_route'])
    assert record['outcomes']['forced_route'] is True
    assert seen[0]['tool_choice']=='route_decision'
    assert set(seen[0]['schema']['required'])=={'skill_id','second_choice','lookups'}
    assert record['routing_schema_sha256']==model.routing_schema_sha256()
    record['outcomes'].update({key:True for key in CRITICAL})
    assert record_matches(profile,record,routing=True)
    stale=deepcopy(record);stale['routing_schema_sha256']='0'*64
    assert not record_matches(profile,stale,routing=True)
    assert record_matches(profile,stale)


@pytest.mark.parametrize('value',[{'ok':True},{'skill_id':'statistics','second_choice':'statistics','lookups':[]},
    {'skill_id':'not-offered','second_choice':None,'lookups':[]}])
def test_old_or_invalid_route_probe_cannot_qualify(value):
    record=qualify(scripted_profile(),lambda *_:dict(tool_call=dict(name='route_decision',arguments=value)),cases=['forced_route'])
    assert record['outcomes']['forced_route'] is False


@pytest.mark.parametrize('adapter',['responses','chat'])
def test_real_route_schema_uses_named_strict_call_on_both_adapters(adapter):
    from railway_engine.runtime.routing.model import route_schema
    tool=dict(name='route_decision',description='Route',strict=True,parameters=route_schema(('statistics','refusal')))
    wire=build_request(Profile('course','synthetic','model',None,adapter=adapter),[],[tool],None,None,2048,'route_decision')
    assert wire['parallel_tool_calls'] is False
    fn=wire['tools'][0]['function'] if adapter=='chat' else wire['tools'][0]
    assert fn['strict'] is True and fn['parameters']==tool['parameters']
    choice=wire['tool_choice']['function'] if adapter=='chat' else wire['tool_choice']
    assert choice['name']=='route_decision'


def test_gateway_probe_uses_route_question_and_forces_route():
    class Gateway:
        from railway_engine.models.settings import load_settings
        settings=load_settings()
        profile=scripted_profile()
        calls=[]
        def complete(self,*args,**kwargs):
            self.calls.append((args,kwargs))
            return dict(tool_call=dict(name='route_decision',arguments=dict(skill_id='statistics',second_choice=None,lookups=[])))
    gateway=Gateway()
    result=qualify(gateway.profile,GatewayProbe(gateway,dict(kind='agent',agent_run_id='fixture')),cases=['forced_route'])
    assert result['outcomes']['forced_route'] is True
    args,kwargs=gateway.calls[0]
    assert kwargs['tool_choice']=='route_decision'
    assert 'statistics' in args[1][-1]['content']
    assert 'skill_id' in args[2][0]['parameters']['properties']
