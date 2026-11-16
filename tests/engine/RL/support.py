"""Scripted model boundary only; all evidence, calculations and widgets are real."""
import asyncio
import json
import time
from uuid import uuid4

from railway_engine.runtime.loop.ports import Ports
from railway_engine.runtime.loop.service import Loop
from railway_engine.runtime.routing.checks import claim_template
from railway_engine.tools.evidence.service import EvidenceTools
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions


class Scripted:
    def __init__(self, *, missing=False, poison=False, unknown_usage=False):
        self.missing,self.poison=missing,poison
        self.unknown_usage=unknown_usage
        self.calls=0

    def complete(self,role,messages,tools,output_schema,images,run_ref,priority,**kwargs):
        self.calls+=1
        history=[json.loads(m["content"]) for m in messages if m["role"]=="tool"]
        n=len(history)
        if n==0:
            name="catalog_search"
            args=dict(query="passenger kilometres",kind="metrics",metric_id=None,binding_id=None,dimension_id=None,limit=8,cursor=None,as_of=None)
        elif n==1:
            name="stats_query"
            args=dict(metric_id="rail.passenger_km",binding_id=None,geo=["HU"] if self.missing else ["HU","AT"],frequency="A",period_from="2010",
                period_to="2023" if self.missing else "2014",rollup_to=None,dim1=None,values1=[],dim2=None,values2=[],group_by=[],other_publishers="none",as_of=None)
        elif n==2:
            name="analyze"
            args=dict(handle=history[1]["result"]["handle"],recipe="difference",left_row_id=None,right_row_id=None,from_period="2010",
                to_period="2023" if self.missing else "2014",base_period=None,per=["geo"])
        elif n==3:
            name="render_widget"
            args=dict(handle=history[1]["result"]["handle"],preset="line",title=None)
        else:
            name="final_answer"
            widget=history[3]["result"]["data"]
            args=dict(status="completed",reason=None,answer_type="comparison",claims=history[2]["metadata"]["railway/claims"],
                verdicts=[],coverage=[],widget_refs=[dict(widget_id=widget["widget_id"],version=widget["version"])],limitations=[],question=None,next_actions=[])
            if self.poison: args["claims"][0]["text"]="The value is 999999."
        return dict(tool_call=dict(name=name,arguments=args,call_id="script-"+str(n)),cost={"settled":None if self.unknown_usage else 0})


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


async def exercise(db,ctx,*,missing=False,poison=False,cancelled=False,unknown_usage=False):
    cancel=asyncio.Event()
    if cancelled: cancel.set()
    deadline=time.monotonic()+45
    model=Scripted(missing=missing,poison=poison,unknown_usage=unknown_usage)
    ports=LocalPorts(db,db,db,model,evidence_url="",workspace_url="",cancel=cancel,deadline=deadline)
    question="Compare annual rail passenger-kilometres in Hungary from 2010 to 2023" if missing else "Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014"
    message=dict(conversation_id=ctx["conversation_id"],client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text=question),selection=[],answer_to=None,report_id=None)
    events=[event async for event in Loop(ports).run(ctx["workspace_id"],ctx["conversation_id"],message,context=ctx,cancel=cancel,deadline=deadline)]
    if cancelled: assert model.calls==0
    if unknown_usage: assert model.calls==1
    return events
