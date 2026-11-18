from railway_engine.models import Profile
from railway_engine.models.qualification import GatewayProbe, qualify
from railway_engine.models.cli import main


def test_minimal_qualification_runs_only_requested_checks_and_records_identity(tmp_path):
    profile=Profile('hosted','openai','gpt-6-luna','gpt-6',adapter='responses',reasoning_effort='medium')
    calls=[]
    def probe(case,payload):
        calls.append(case)
        arguments = dict(skill_id='statistics',second_choice=None,lookups=[]) if case=='forced_route' else {'ok':True}
        return dict(tool_call={'name':payload['name'],'arguments':arguments},usage={'input':3,'output':2},observed=True)
    assert main(['qualify','--profiles','hosted','--checks','named_tool_choice,forced_final,forced_route,usage_fields','--out',str(tmp_path)],
        profiles={'hosted':profile},probes={'hosted':probe})==0
    assert calls==['named_tool_choice','forced_final','forced_route','usage_fields']
    import json
    record=json.loads((tmp_path/'hosted.json').read_text())
    assert record['reasoning_effort']=='medium' and record['outcomes']['tool_calling']
    assert record['outcomes']['image_input'] is None


def test_gateway_probe_forwards_deadline_and_output_allowance():
    class FakeGateway:
        from railway_engine.models.settings import load_settings
        settings=load_settings()
        def complete(self,*args,**kwargs):
            self.kwargs=kwargs
            return {'tool_call':{'name':'x','arguments':{'ok':True}}}
    gateway=FakeGateway()
    probe=GatewayProbe(gateway,{'kind':'agent','agent_run_id':'test'},deadline=123,max_output_tokens=1024)
    probe('named_tool_choice',{'name':'x','schema':{'type':'object'}})
    assert gateway.kwargs['deadline']==123 and gateway.kwargs['max_output_tokens']==1024


def test_qualification_stops_on_unknown_usage_without_another_paid_probe():
    calls=[]
    def probe(case,payload):
        calls.append(case)
        return {'tool_call':{'name':payload['name'],'arguments':{'ok':True}},'cost':{'settled':None}}
    record=qualify(Profile('hosted','openai','gpt-6-luna',None),probe,
        cases=['named_tool_choice','forced_final','forced_route'],fail_fast=True)
    assert calls==['named_tool_choice']
    assert record['outcomes']['forced_final'] is None
