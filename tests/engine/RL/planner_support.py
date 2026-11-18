"""Explicit scripted provider fixtures; no production language interpretation."""
from types import SimpleNamespace
from uuid import uuid4
from railway_engine.ask.wire import encode_ask


class SelectedModel:
    """One ledgered wrong_skill preflight, followed by the original edit script."""
    planning_qualified=True
    settings=SimpleNamespace(role=lambda role:{'priority':'interactive'})
    def __init__(self,model,db,context):
        self.model,self.db,self.context=model,db,context
        self.preflights=0

    def complete(self,role,messages,tools,*args,**kwargs):
        if 'wrong_skill' in {tool['name'] for tool in tools}:
            self.preflights+=1
            assert self.preflights==1 and kwargs['tool_choice']=='required'
            receipt=self.db.execute("INSERT INTO ops.model_call(workspace_id,agent_run_id,role_label,model_profile,provider,model_id,"
                "prompt_version,input_digest,status,usage_known,role_setting_version) "
                "VALUES (%s,%s,%s,'synthetic','scripted','scripted',%s,%s,'ok',true,'test') RETURNING id",
                (self.context['workspace_id'],self.context['agent_run_id'],role,kwargs['prompt_version'],'a'*64)).fetchone()[0]
            return dict(model_attempt_id=str(receipt),cost={'settled':0},tool_call=dict(call_id=str(uuid4()),
                name='wrong_skill',arguments={'skill_id':'widget-edit'}))
        return self.model.complete(role,messages,tools,*args,**kwargs)


class PlannedModel:
    """The supplied Ask is the scripted interpretation, never derived from prose."""
    planning_qualified=True
    settings=SimpleNamespace(role=lambda role:{'priority':'interactive'})
    def __init__(self,value,*,failure=None):
        self.value,self.failure=value,failure
        self.calls=0

    def complete(self,role,messages,tools,*args,**kwargs):
        from railway_engine.runtime.loop.ports import TurnFailure
        self.calls+=1
        if self.failure=='provider':raise TurnFailure('MODEL_UNAVAILABLE','Scripted unavailable')
        if self.failure=='malformed':return dict(cost={'settled':0})
        if self.calls==1:
            name='catalogue_search';arguments={'lookups':[{'text':self.value['measures'][0]['metric'],'kind':'metric'}]}
        else:
            name='submit_plan';arguments=dict(ask=encode_ask(self.value),patch=None,base_ref=None)
        return dict(cost={'settled':None if self.failure=='usage' else 0},model_attempt_id=str(uuid4()),
            tool_call=dict(call_id=str(uuid4()),name=name,arguments=arguments))
