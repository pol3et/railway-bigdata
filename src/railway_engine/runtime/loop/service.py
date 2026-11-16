"""One bounded statistics turn; ST persists yielded contract events."""
import asyncio
from copy import deepcopy
import json
import time
import logging
from collections.abc import AsyncIterator
from dataclasses import asdict
from jsonschema import ValidationError
import httpx
import psycopg

from railway_engine.calculations.contracts import validator
from railway_engine.contracts import RequestContext, StreamChatRequest, StreamEvent
from railway_engine.runtime.routing.service import ROOT, route
from railway_engine.runtime.prompts import load_prompt
from railway_engine.runtime.routing.checks import validate_answer
from .ports import TurnFailure, open_ports
from railway_engine.runtime.routing.statistics import MissingScope, ScopeError
from .subject import SubjectChoice, explanation_subject, understood
from .statistics_scope import admit_call, check_results, coverage_gaps, check_chart, limitations

TOOL_NAMES=("catalog_search","stats_query","record_get","analyze","render_widget","final_answer")
TOOL_DESCRIPTIONS={
    'catalog_search':'Find accepted railway metrics. Use kind metrics and limit at most 8; follow next_cursor for another page.',
    'stats_query':'Read native country series from frozen published observations; use the returned metric and binding IDs. No rollups or publisher substitution.',
    'record_get':'Read an exact frozen source record by its recorded ID.',
    'analyze':'Calculate difference or percent_change between periods through the exact executor. Use the stats_query handle; never calculate values yourself.',
    'render_widget':'Commit a checked stats_query view: key_number for a native lookup, line after comparison analysis. Use title null.',
    'final_answer':'Return only supplied claim templates and value references, copied exactly, with the committed widget reference. Empty verdicts, coverage, limitations and actions.'}


def definitions(names=TOOL_NAMES):
    from railway_engine.calculations.contracts import _schemas
    schemas,_=_schemas()
    def expand(node):
        if isinstance(node,list): return [expand(x) for x in node]
        if not isinstance(node,dict): return node
        if "$ref" in node:
            uri,_,fragment=node["$ref"].partition("#")
            target=schemas[uri]
            if fragment:
                for k in fragment.lstrip("/").split("/"): target=target[k]
            return expand(target)
        return {k:expand(v) for k,v in node.items() if k not in ("$schema","$id","$defs")}
    return [dict(name=name,description=TOOL_DESCRIPTIONS.get(name,"Typed selected-widget edit operation."),parameters=expand(json.loads((ROOT/"contracts/tools"/f"{name}.model.schema.json").read_text()))) for name in names]


def local_answer(status, reason, widgets, message):
    return dict(status=status,reason=reason,answer_type="refusal" if status=="refused" else "comparison",
        claims=[],verdicts=[],coverage=[],widget_refs=widgets,limitations=[message],question=None,next_actions=[])


def model_result(name, payload, metadata):
    """Planning needs identities and checked templates; cells stay in storage/UI."""
    result = {k: payload[k] for k in ('ok', 'kind', 'handle', 'row_count') if k in payload}
    if name == 'catalog_search':
        result = payload
    elif name == 'render_widget':
        result['data'] = {k: payload['data'][k] for k in ('widget_id', 'version')}
    return dict(result=result, metadata={k: metadata[k] for k in ('railway/claims',) if k in metadata})


def strict_parameters(schema):
    """Provider subset only; canonical schemas/host guards retain all checks."""
    result={k:deepcopy(schema[k]) for k in ('type','enum','required','additionalProperties') if k in schema}
    if 'const' in schema:result['enum']=[schema['const']]
    if 'properties' in schema:result['properties']={k:strict_parameters(v) for k,v in schema['properties'].items()}
    if 'items' in schema:result['items']=strict_parameters(schema['items'])
    if 'anyOf' in schema:result['anyOf']=[strict_parameters(v) for v in schema['anyOf']]
    return result


def literal_schema(value):
    """The final tool may copy checked facts, never introduce new prose/refs."""
    if isinstance(value,dict):
        return dict(type='object',properties={k:literal_schema(v) for k,v in value.items()},
            required=list(value),additionalProperties=False)
    if isinstance(value,list):
        items={'anyOf':[literal_schema(v) for v in value]} if value else {'type':'string'}
        return dict(type='array',items=items,minItems=len(value),maxItems=len(value))
    if value is None:return {'type':'null'}
    return dict(type='boolean' if type(value) is bool else 'integer' if type(value) is int else 'string',enum=[value])


def planning_definitions(scope, source, analysis, widgets, *, final_draft=None):
    if widgets:
        tools=definitions(('final_answer',))
        if final_draft is not None:
            tools[0].update(parameters=strict_parameters(literal_schema(final_draft)),strict=True)
        return tools
    if source is None and scope.recipe!='lookup' and not getattr(scope, 'full_published_range', False):
        return definitions()
    if source is None:
        tools=definitions(('stats_query',))
        args=dict(metric_id=scope.metric_id,binding_id=scope.binding_id,geo=list(scope.geos),frequency=scope.frequency,
            period_from=scope.period_from,period_to=scope.period_to,rollup_to=None,dim1=None,values1=[],dim2=None,
            values2=[],group_by=[],other_publishers='none',as_of=None)
    elif scope.recipe!='lookup' and analysis is None:
        tools=definitions(('analyze',))
        args=dict(handle=source['handle'],recipe=scope.recipe,from_period=scope.period_from,to_period=scope.period_to,
            base_period=None,left_row_id=None,right_row_id=None,per=['geo'])
    else:
        tools=definitions(('render_widget',))
        args=dict(handle=source['handle'],preset='key_number' if scope.recipe=='lookup' else 'line',title=None)
    tools[0]['strict']=True
    tools[0]['parameters']=strict_parameters(literal_schema(args))
    return tools


class Loop:
    def __init__(self, ports): self.ports=ports

    async def run(self,workspace_id,conversation_id,user_message,*,context,cancel,deadline):
        start=time.monotonic(); seq=0; widgets=[]; cost=0; known=True; first_widget=None
        scope=source=analysis=scope_check=None
        available=None
        def event(kind,data,part):
            nonlocal seq
            if kind == "data-answer" and data.get("status") == "refused" and available is not None:
                from railway_engine.runtime.routing.capabilities import refusal
                if not any("Try:" in c["detail"] for c in data["coverage"]):
                    data=dict(data, coverage=[*data["coverage"], dict(scope="Available alternatives",state="not_covered",
                        detail=refusal("The requested scope cannot be answered from the held cells.", available, question),fetch_candidates=[])])
            e=dict(seq=seq+1,part_id=part,type=kind,data=data)
            validator("schema/stream.schema.json").validate(e)
            seq+=1
            return e
        run_id=context["agent_run_id"]
        status,reason="failed","INTERNAL_ERROR"
        try:
            validator("schema/request-context.schema.json").validate(context)
            validator("schema/stream.schema.json#/$defs/ChatRequest").validate(user_message)
            if context["workspace_id"]!=workspace_id or context["conversation_id"]!=conversation_id or user_message["conversation_id"]!=conversation_id:
                raise TurnFailure("SCOPE_MISMATCH","Request scope differs from the admitted run.")
            self.ports.check()
            question=user_message["message"]["text"]
            from railway_engine.runtime.routing.widget_edit import classify
            direct = classify(question, bool(user_message['selection'])) == 'undo'
            from railway_engine.runtime.routing.document_checks import is_document_choice
            if (user_message['answer_to'] and not is_document_choice(question)) or direct:
                from .edit import run as run_edit
                async for update in run_edit(self.ports,user_message,context,cancel,deadline):
                    yield update
                return
            from railway_engine.runtime.routing.capabilities import describe, is_capability_question, answer as capability_answer
            if is_capability_question(question):
                available=describe(await self.ports.catalogue(context))
                yield event("data-answer",capability_answer(available),"a:"+run_id)
                yield event("data-run",dict(status="completed",finish_reason="answered",widget_ids=[],
                    latency_ms=int((time.monotonic()-start)*1000),first_widget_ms=None,spend_micros=0,budget="settled"),"r:"+run_id)
                return
            from .sources import is_source_question, selected_sources, source_data
            if is_source_question(user_message['message']['text']):
                yield event('data-progress',dict(operation_id=run_id,tool_call_id=None,slot_id=None,stage='evidence',status='running',
                    label='Reading the selected saved sources',elapsed_ms=0,completed=None,total=None,placement=None),'op:'+run_id)
                captures, lines, ref = await selected_sources(self.ports,user_message,context)
                for capture in captures:
                    yield event('data-source',source_data(capture),'ev:'+capture['evidence_id'])
                answer=local_answer('completed',None,[ref],'')
                answer.update(answer_type='coverage',limitations=lines)
                yield event('data-answer',answer,'a:'+run_id)
                yield event('data-run',dict(status='completed',finish_reason='sources',widget_ids=[ref['widget_id']],
                    latency_ms=int((time.monotonic()-start)*1000),first_widget_ms=None,spend_micros=0,budget='settled'),'r:'+run_id)
                return
            from railway_engine.runtime.routing.explain import is_explanation
            explanation = is_explanation(question)
            if explanation:
                catalogue = await self.ports.catalogue(context)
                subject = await explanation_subject(self.ports, user_message, context, question, catalogue)
                raise TurnFailure('UNSUPPORTED_FEATURE', understood(subject, catalogue))
            if user_message['selection'] or classify(question,False):
                from .edit import run as run_edit
                async for update in run_edit(self.ports,user_message,context,cancel,deadline):
                    yield update
                return
            from railway_engine.runtime.routing.document_checks import is_document_question
            if is_document_question(question):
                from .document import run as run_document
                async for update in run_document(self.ports,user_message,context,cancel,deadline):
                    yield update
                return
            from railway_engine.runtime.routing.project_checks import is_project_question
            if is_project_question(user_message['message']['text']):
                from .project import run_project
                async for update in run_project(self.ports,user_message,context=context,cancel=cancel,deadline=deadline):
                    yield update
                return
            yield event("data-progress",dict(operation_id=run_id,tool_call_id=None,slot_id=None,stage="evidence",status="running",
                label="Freezing published evidence",elapsed_ms=0,completed=None,total=None,placement=None),"op:"+run_id)
            question=user_message["message"]["text"]
            if user_message["selection"] or user_message["answer_to"]:
                raise TurnFailure("UNSUPPORTED_FEATURE","This version supports new native statistics comparisons only.")
            ctx=await self.ports.record(context,1,"snapshot",{})
            try:
                manifest,scope=await self.ports.freeze_statistics(ctx,question)
            except MissingScope:
                # The first attempt stopped before numeric collection and
                # rolled back. Resolve missing slots from checked report data.
                manifest,scope=await self.ports.freeze_statistics(ctx,question,request=user_message)
            available=describe(manifest["catalogue"])
            ctx=await self.ports.record(context,2,"request_scope",dict(schema_version=1,**asdict(scope)))
            messages=[dict(role="system",content=load_prompt(ROOT/"config/prompts/analyst.md")),dict(role="user",content=question)]
            messages.append(dict(role="system",content="Trusted request scope (fixed before tool choices): "+json.dumps(asdict(scope))+". Unmet checks: exact requested grid, native observed claim for lookup (no analyze) or per-country calculation for comparison, checked widget. Null binding means the pinned binding. Never substitute dates or countries. Use empty model coverage and limitations; the host derives them."))
            tools=definitions(); seen=set(); claims=[]; selected=None; tool_count=0; forced_call=None
            for step in range(20):
                self.ports.check(6)
                try:
                    if forced_call:
                        reply=dict(tool_call=forced_call,cost={"settled":0})
                        forced_call=None
                    else:
                        draft=dict(status='completed',reason=None,answer_type='key_number' if scope.recipe=='lookup' else 'comparison',
                            claims=claims,verdicts=[],coverage=[],widget_refs=widgets,limitations=[],question=None,next_actions=[])
                        reply=await self.ports.complete(messages,planning_definitions(scope,source,analysis,widgets,final_draft=draft),ctx,step)
                except TurnFailure:
                    # Admission or provider completion may have left a reservation.
                    # Only G's ledger can reconcile it; never label it zero spend.
                    known=False
                    raise
                charge=reply.get("cost",{}).get("settled")
                known &= charge is not None
                if charge is None:
                    raise TurnFailure('USAGE_UNKNOWN','Provider usage is incomplete; the reservation is retained and exploration stops.')
                cost+=charge or 0
                call=reply.get("tool_call")
                if not call or call["name"] not in TOOL_NAMES or not call.get("call_id"):
                    raise TurnFailure("INVALID_MODEL_OUTPUT","The model did not return one permitted typed call.")
                name,args=call["name"],call["arguments"]
                validator(f"tools/{name}.model.schema.json").validate(args)
                signature=json.dumps([name,args],sort_keys=True)
                if signature in seen:
                    raise TurnFailure("NO_PROGRESS","A repeated tool call stopped exploration.")
                seen.add(signature)
                if name=="final_answer":
                    if not selected or (scope.recipe != "lookup" and analysis is None):
                        raise TurnFailure("CHECK_FAILED","The comparison lacks recorded changes.")
                    source=await asyncio.to_thread(self.ports.result,ctx,source["handle"])
                    if analysis is not None:
                        analysis=await asyncio.to_thread(self.ports.result,ctx,analysis["handle"])
                    for ref in widgets:
                        check_chart(scope,await self.ports.widget(ctx,**ref),source,ref)
                    def guarded(draft):
                        return validate_answer(draft,lambda h:self.ports.result(ctx,h),manifest_handle=self.ports.manifest_handle,widgets=widgets,scope=scope,source=source,analysis=analysis)
                    policy=getattr(self.ports,'evaluation_policy',None)
                    checked=await asyncio.to_thread(policy.answer,args,guarded) if policy else await asyncio.to_thread(guarded,args)
                    self.ports.check()
                    yield event("data-answer",checked,"a:"+run_id)
                    status=checked["status"]; reason="PARTIAL_COVERAGE" if status=="partial" else "answered"
                    break
                if tool_count>=16:
                    raise TurnFailure("BUDGET_REACHED","The tool-call limit was reached.")
                tool_count+=1
                admit_call(scope,name,args,source_handle=source["handle"] if source else None)
                if name=="stats_query":
                    # A null binding is the host-pinned default, never a fresh selection.
                    args=dict(args,binding_id=scope.binding_id)
                    analysis=None; claims=[]; scope_check=None
                if name=="render_widget":
                    if not selected or (scope.recipe != "lookup" and analysis is None):
                        raise TurnFailure("CHECK_FAILED","Draw only the analyzed native series.")
                    source=await asyncio.to_thread(self.ports.result,ctx,source["handle"])
                    if analysis is not None:
                        analysis=await asyncio.to_thread(self.ports.result,ctx,analysis["handle"])
                    scope_check=check_results(scope,source,analysis)
                    if scope.recipe == "lookup" and widgets:
                        raise TurnFailure("CHECK_FAILED", "A native lookup commits exactly one widget.")
                ctx=await self.ports.record(context,tool_count+2,name,args)
                payload,meta=await self.ports.tool(name,args,ctx)
                if not payload["ok"]:
                    raise TurnFailure(payload["code"],payload["message"])
                if name=="catalog_search" and not payload["row_count"]:
                    raise TurnFailure("NO_EVIDENCE","No matching accepted metric is held.")
                if name=="stats_query":
                    selected=payload
                    stored=await asyncio.to_thread(self.ports.result,ctx,payload["handle"])
                    source=stored
                    scope_check=check_results(scope,source,None)
                    for c in stored["render_tables"]["captures"]:
                        selector=deepcopy(c["selector"])
                        yield event("data-source",dict(source_id=c["fetch_id"],evidence_id=c["evidence_id"],kind="table_cell",title=c["title"],
                            publisher=c["publisher"],edition_ref=c["edition_id"],known_from=c["known_from"].replace("+00:00","Z"),
                            locator=dict(page=None,page_size_pt=None,boxes_pt=[],boxes_norm=[],char_offsets={"start":0,"end":0},selector=selector),
                            retention=c["retention"],display="full",strength=c["strength"],publisher_url=c["requested_uri"],flags=[],role="observation"),"ev:"+c["evidence_id"])
                    if scope.recipe == "lookup" and scope_check.status == "completed":
                        from railway_engine.runtime.routing.checks import claim_template
                        row=source["data"][0]
                        meta=dict(meta)
                        meta["railway/claims"]=[dict(id="native-"+scope.geos[0],text=claim_template(source,row,"value"),
                            relation="observed",evidence_ids=row["evidence_ids"],
                            value_refs=[dict(ref="v1",handle=source["handle"],row_id=row["row_id"],column="value")],
                            quote_refs=[],corroborated_by=[],independence=None)]
                        claims=meta['railway/claims']
                    gaps=coverage_gaps(scope_check)
                    yield event("data-coverage",dict(scope_key="statistics",gaps=gaps),"cov:"+run_id+":statistics")
                    if scope.recipe == "lookup" and scope_check.status == "refused":
                        if source["data"][0]["cells"]["value"]["value"] is None:
                            forced_call=dict(name="render_widget",arguments=dict(handle=source["handle"],preset="key_number",title=None),call_id="host-missing-number")
                        else:
                            answer=local_answer("refused",None,[],"")
                            answer.update(coverage=list(scope_check.coverage),limitations=limitations(scope))
                            self.ports.check()
                            yield event("data-answer",answer,"a:"+run_id)
                            status,reason="refused",scope_check.finish_reason
                            break
                if name=="analyze":
                    if not selected or args["handle"]!=selected["handle"]:
                        raise TurnFailure("CHECK_FAILED","Analysis must use the selected native series.")
                    analysis=await asyncio.to_thread(self.ports.result,ctx,payload["handle"])
                    scope_check=check_results(scope,source,analysis)
                    claims=meta.get("railway/claims",[])
                    if not scope_check.successful_countries:
                        forced_call=dict(name="render_widget",arguments=dict(handle=source["handle"],preset="line",title=None),call_id="host-partial-chart")
                    yield event("data-coverage",dict(scope_key="statistics",gaps=coverage_gaps(scope_check)),"cov:"+run_id+":statistics")
                if name=="render_widget":
                    ref=dict(widget_id=payload["data"]["widget_id"],version=payload["data"]["version"])
                    full=await self.ports.widget(ctx,**ref)
                    check_chart(scope,full,source,ref)
                    packet=full["presentation"]
                    spec=deepcopy(full["spec"]); spec["view"]=packet["view"]
                    self.ports.check()
                    widgets.append(ref); first_widget=int((time.monotonic()-start)*1000)
                    yield event("data-widget",dict(**ref,slot_id=None,state="ready",spec=spec,render_tables=packet["render_tables"],cells=packet["cells"],
                        layout_hints=dict(min_cols=4,min_rows=3,pref_cols=8,pref_rows=5,aspect=None,compact_preset=None,compact_below_cols=None),
                        placement=dict(mode="append",anchor_widget_id=None),diagnostics=full["execution"]["diagnostics"]),f"w:{ref['widget_id']}:{ref['version']}")
                    if not scope_check.successful_countries:
                        answer=local_answer(scope_check.status,None,widgets,"")
                        answer.update(coverage=list(scope_check.coverage),limitations=limitations(scope))
                        self.ports.check()
                        yield event("data-answer",answer,"a:"+run_id)
                        status,reason=scope_check.status,scope_check.finish_reason
                        break
                assistant=dict(role="assistant",content=None,tool_calls=[dict(id=call["call_id"],type="function",function=dict(name=name,arguments=json.dumps(args)))])
                if reply.get('provider_items'):
                    assistant['provider_items']=reply['provider_items']
                messages.append(assistant)
                messages.append(dict(role="tool",tool_call_id=call["call_id"],content=json.dumps(model_result(name,payload,meta))))
            else:
                raise TurnFailure("BUDGET_REACHED","The model-call limit was reached.")
        except (TurnFailure,TimeoutError,ValueError,KeyError,TypeError,ValidationError,httpx.HTTPError,psycopg.Error) as exc:
            logging.getLogger(__name__).debug("Turn stopped", exc_info=True)
            reason=exc.code if isinstance(exc,(TurnFailure,ScopeError)) else ('CANCELLED' if cancel.is_set() else 'TIMEOUT') if isinstance(exc,TimeoutError) else "CHECK_FAILED"
            status="cancelled" if reason=="CANCELLED" else "partial" if widgets or reason in ("TIMEOUT","BUDGET_REACHED","NO_PROGRESS") else "failed" if reason in ("MODEL_UNAVAILABLE","TOOL_UNAVAILABLE","CONFIGURATION_MISSING","MODEL_UNQUALIFIED","USAGE_UNKNOWN") else "refused"
            if status in ("partial","refused"):
                answer=local_answer(status,"budget_reached" if reason in ("TIMEOUT","BUDGET_REACHED") else "no_progress" if reason=="NO_PROGRESS" else None,
                    widgets,("Checked work is retained. " if widgets else "")+(str(exc) if isinstance(exc,(TurnFailure,ScopeError)) else "The proposed answer failed the implemented checks."))
                if isinstance(exc, (MissingScope, SubjectChoice)):
                    answer.update(answer_type='clarification', limitations=[str(exc)])
                    available = None
                elif status == "refused" and isinstance(exc, ScopeError) and available is not None:
                    from railway_engine.runtime.routing.capabilities import refusal
                    # Metadata guidance is host-owned; it contains no numeric result claims.
                    detail=refusal(str(exc), available, question)
                    answer["limitations"]=[]
                    answer["coverage"]=[dict(scope="Requested scope",state="not_covered",detail=detail[:2000],fetch_candidates=[])]
                elif status == "refused" and isinstance(exc, ScopeError):
                    # Resolution failed before numeric collection. Offer the
                    # existing capability question without reopening the corpus.
                    answer["limitations"]=[]
                    answer["coverage"]=[dict(scope="Requested scope",state="not_covered",
                        detail=(str(exc)+' Try: “What can I research?” for published measures, countries and periods.')[:2000],
                        fetch_candidates=[])]
                if widgets and scope_check:
                    answer["coverage"]=list(scope_check.coverage)
                yield event("data-answer",answer,"a:"+run_id)
        yield event("data-run",dict(status=status,finish_reason=reason,widget_ids=[r["widget_id"] for r in widgets],
            latency_ms=int((time.monotonic()-start)*1000),first_widget_ms=first_widget,spend_micros=cost if known else None,budget="settled" if known else "reserved"),"r:"+run_id)


async def run_turn(workspace_id: str, conversation_id: str, user_message: StreamChatRequest, *, context: RequestContext,
                   cancel: asyncio.Event, deadline: float, model_options=None, evaluation_policy=None) -> AsyncIterator[StreamEvent]:
    if evaluation_policy is not None:
        from .policy import EvaluationPolicy
        if not isinstance(evaluation_policy,EvaluationPolicy):raise ValueError('internal evaluation policy required')
    started=False
    try:
        async with open_ports(context,cancel,deadline,**({'model_options':model_options} if model_options is not None else {})) as ports:
            ports.evaluation_policy=evaluation_policy
            started=True
            async for event in Loop(ports).run(workspace_id,conversation_id,user_message,context=context,cancel=cancel,deadline=deadline):
                yield event
    except (TurnFailure,ValueError,KeyError,OSError,psycopg.Error) as exc:
        if started: raise
        yield dict(seq=1,part_id='r:'+context['agent_run_id'],type='data-run',data=dict(status='failed',
            finish_reason=exc.code if isinstance(exc,TurnFailure) else 'CONFIGURATION_MISSING',widget_ids=[],
            latency_ms=0,first_widget_ms=None,spend_micros=None if getattr(exc,'unresolved_attempt_id',None) else 0,
            budget='reserved' if getattr(exc,'unresolved_attempt_id',None) else 'settled'))
