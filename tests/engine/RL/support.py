"""Scripted model boundary only; all evidence, calculations and widgets are real."""
import asyncio
import json
import time
from types import SimpleNamespace
from uuid import uuid4

from railway_engine.runtime.loop.ports import Ports
from railway_engine.runtime.loop.service import Loop
from railway_engine.runtime.routing.checks import claim_template
from railway_engine.tools.evidence.service import EvidenceTools
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions


class Scripted:
    planning_qualified=True
    settings=SimpleNamespace(role=lambda role:{'priority':'interactive'})
    def __init__(self,*,missing=False,poison=False,unknown_usage=False):
        from tests.engine.SS.fixtures import ask_value
        self.missing,self.poison,self.unknown_usage=missing,poison,unknown_usage
        self.calls=0
        self.value=ask_value(geos=('HU',) if missing else ('HU','AT'),last='2023' if missing else '2014')
        self.value['measures'][0]['from']={'heard':'rail passenger-kilometres'}
        self.value['geos']=[{'id':g,'from':{'heard':name}} for g,name in [('HU','Hungary'),('AT','Austria')] if g in ('HU',) or not missing]
        self.value['period']['origin']={'heard':'2010 to '+self.value['period']['to']}

    def complete(self,role,messages,tools,*args,**kwargs):
        from railway_engine.ask.wire import encode_ask
        self.calls+=1
        if self.calls==1:
            name='catalogue_search';arguments={'lookups':[{'text':'rail passenger kilometres','kind':'metric'}]}
        elif self.poison:
            name='final_answer';arguments={'claims':[{'text':'999999'}]}
        else:
            name='submit_plan';arguments=dict(ask=encode_ask(self.value),patch=None,base_ref=None)
        return dict(tool_call=dict(name=name,arguments=arguments,call_id=str(uuid4())),
            cost={'settled':None if self.unknown_usage else 0})


class LocalPorts(Ports):
    async def tool(self,name,args,ctx):
        self.check()
        if name=="render_widget":
            service=WorkspaceTools(WidgetVersions(self.workspace),expires_at=self.expires_at,manifest_handle=self.manifest_handle)
        else:
            service=EvidenceTools(self.evidence,manifest_handle=self.manifest_handle,expires_at=self.expires_at)
        result=service.call(name,args,ctx)
        meta={}
        if result["ok"] and name!="render_widget":
            meta["railway/facts"]=service.facts(ctx,result["handle"])
        if result["ok"] and name=="analyze":
            stored=service.result(ctx,result["handle"])
            meta["railway/claims"]=[dict(id="change-"+row["values"]["geo"],text=claim_template(stored,row,args["recipe"]),relation="derived",
                evidence_ids=row["evidence_ids"],value_refs=[dict(ref="v1",handle=result["handle"],row_id=row["row_id"],column=args["recipe"])],
                quote_refs=[],corroborated_by=[],independence=None) for row in stored["data"]]
        return result,meta


async def exercise(db,ctx,*,missing=False,poison=False,cancelled=False,unknown_usage=False,request=None):
    cancel=asyncio.Event()
    if cancelled: cancel.set()
    deadline=time.monotonic()+45
    model=Scripted(missing=missing,poison=poison,unknown_usage=unknown_usage)
    ports=LocalPorts(db,db,db,model,evidence_url="",workspace_url="",cancel=cancel,deadline=deadline)
    from .routing_support import routed_ports
    routed_ports(ports,'statistics')
    question="Compare annual rail passenger-kilometres in Hungary from 2010 to 2023" if missing else "Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014"
    from railway_engine.api.stream.store import Store
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    if request is None:
        boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Runtime numeric proof'))
        message=boot|dict(client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text=question),selection=[],answer_to=None)
        ctx.update(stream.admit(message)['context'])
    else:
        message=request
    events=[event async for event in Loop(ports).run(ctx['workspace_id'],ctx['conversation_id'],message,context=ctx,cancel=cancel,deadline=deadline)]
    if cancelled: assert model.calls==0
    if unknown_usage: assert model.calls==1
    return events
