"""Explicit scripted provider fixtures; no production language interpretation."""
from types import SimpleNamespace
from uuid import uuid4
from railway_engine.ask.wire import encode_ask as wire_ask


def encode_ask(value):
    """Supply explicit output readings for the pre-existing synthetic scripts.

    QA regressions use independently annotated user readings instead; this
    helper only migrates mechanical scripted-provider fixtures to the new wire.
    """
    from copy import deepcopy
    from .intent_fixtures import requirement
    value=deepcopy(value)
    if 'requested' not in value:
        value['requested']=[]
        for output in value['outputs']:
            if output['show']=='series':
                value['requested'].append(requirement('series',source=output.get('source',0)))
            elif output['step'] < len(value['steps']):
                step=value['steps'][output['step']]
                value['requested'].append(requirement(step['op'],fn=step.get('fn'),across=step.get('across'),n=step.get('n')))
        if not value['requested']: value['requested']=[requirement('series')]
    return wire_ask(value)


def summary_reply(messages):
    import json
    payload = json.loads(messages[-1]['content'])
    return dict(cost={'settled':0}, model_attempt_id=str(uuid4()), tool_call=dict(
        name='summary_draft', call_id=str(uuid4()), arguments=dict(version='summary-draft/1', sentences=[
            dict(fact_id=payload['facts'][0]['id'], form='point', segments=payload['forms']['point'])])))


class RoutedModel:
    """One explicit scripted route, followed by the original executor script."""
    planning_qualified=True
    summary_qualified=True
    routing_qualified=True
    profile=SimpleNamespace(capabilities=dict(named_tool_choice=True,tool_calling=True))
    settings=SimpleNamespace(role=lambda role:{'priority':'interactive'})
    def __init__(self,model,skill_id,*,db=None,context=None):
        self.model,self.skill_id=model,skill_id
        self.db,self.context=db,context
        self.preflights=0

    def complete(self,role,messages,tools,*args,**kwargs):
        if kwargs.get('tool_choice')=='summary_draft':
            return summary_reply(messages)
        if kwargs.get('tool_choice')=='route_decision':
            self.preflights+=1
            assert self.preflights==1
            receipt=str(uuid4())
            if self.db is not None:
                receipt=str(self.db.execute("INSERT INTO ops.model_call(workspace_id,agent_run_id,role_label,model_profile,provider,model_id,"
                    "prompt_version,input_digest,status,usage_known,role_setting_version) "
                    "VALUES (%s,%s,%s,'synthetic','scripted','scripted',%s,%s,'ok',true,'test') RETURNING id",
                    (self.context['workspace_id'],self.context['agent_run_id'],role,kwargs['prompt_version'],'a'*64)).fetchone()[0])
            return dict(model_attempt_id=receipt,cost={'settled':0},tool_call=dict(call_id=str(uuid4()),
                name='route_decision',arguments=dict(skill_id=self.skill_id,second_choice=None,lookups=[])))
        return self.model.complete(role,messages,tools,*args,**kwargs)


class SelectedModel(RoutedModel):
    def __init__(self,model,db,context):
        super().__init__(model,'widget-edit',db=db,context=context)

    def complete(self,role,messages,tools,*args,**kwargs):
        if kwargs.get('tool_choice') == 'plan_edit':
            import json
            from tests.engine.ES.plans import plan_for
            return dict(model_attempt_id=str(uuid4()),cost={'settled':0},tool_call=dict(
                call_id=str(uuid4()),name='plan_edit',arguments=plan_for(json.loads(messages[-1]['content'])['request'])))
        return super().complete(role,messages,tools,*args,**kwargs)


class PlannedModel:
    """The supplied Ask is the scripted interpretation, never derived from prose."""
    planning_qualified=True
    summary_qualified=True
    settings=SimpleNamespace(role=lambda role:{'priority':'interactive'})
    def __init__(self,value,*,failure=None):
        self.value,self.failure=value,failure
        self.calls=0

    def complete(self,role,messages,tools,*args,**kwargs):
        from railway_engine.runtime.loop.ports import TurnFailure
        self.calls+=1
        if kwargs.get('tool_choice')=='summary_draft':return summary_reply(messages)
        if self.failure=='provider':raise TurnFailure('MODEL_UNAVAILABLE','Scripted unavailable')
        if self.failure=='malformed':return dict(cost={'settled':0})
        if self.calls==1:
            name='catalogue_search';arguments={'lookups':[{'text':self.value['measures'][0]['metric'],'kind':'metric'}]}
        else:
            name='submit_plan';arguments=dict(ask=encode_ask(self.value),patch=None,base_ref=None)
        return dict(cost={'settled':None if self.failure=='usage' else 0},model_attempt_id=str(uuid4()),
            tool_call=dict(call_id=str(uuid4()),name=name,arguments=arguments))
