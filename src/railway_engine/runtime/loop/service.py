"""One bounded statistics turn; ST persists yielded contract events."""
import asyncio
from copy import deepcopy
import json
import time
import logging
from contextlib import aclosing
from collections.abc import AsyncIterator
from jsonschema import ValidationError
import httpx
import psycopg

from railway_engine.calculations.contracts import validator
from railway_engine.ask.observations import ObservationCallback
from railway_engine.contracts import RequestContext, StreamChatRequest, StreamEvent
from railway_engine.runtime.routing.service import ROOT
from railway_engine.skills.selection import select
from railway_engine.skills.run import SkillRun, bind_run
from .ports import TurnFailure, open_ports
from railway_engine.statistics.types import ScopeError, MissingScope

TOOL_NAMES=("catalog_search","stats_query","record_get","analyze","render_widget","final_answer")
TOOL_DESCRIPTIONS={
    'catalog_search':'Find accepted railway metrics. Use kind metrics and limit at most 8; follow next_cursor for another page.',
    'stats_query':'Read native country series from frozen published observations; use the returned metric and binding IDs. No rollups or publisher substitution.',
    'record_get':'Read an exact frozen source record by its recorded ID.',
    'analyze':'Calculate difference or percent_change between periods through the exact executor. Use the stats_query handle; never calculate values yourself.',
    'render_widget':'Commit a checked stats_query view: key_number for a native lookup, line after comparison analysis. Use title null.',
    'final_answer':'Return only supplied claim templates and value references, copied exactly, with the committed widget reference. Empty verdicts, coverage, limitations and actions.'}


def definitions(names=TOOL_NAMES):
    names = tuple(names)
    if 'web_search' in names:
        raise ValueError('Host-only web search cannot be exposed to a model')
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
    tools = [dict(name=name,description=TOOL_DESCRIPTIONS.get(name,"Typed selected-widget edit operation."),parameters=expand(json.loads((ROOT/"contracts/tools"/f"{name}.model.schema.json").read_text()))) for name in names]
    for tool in tools:
        if tool['name'] == 'final_answer':
            # Paid actions are appended only by the checked host offer hook.
            # Preserve the existing model wire contract and replay prefixes.
            kind = tool['parameters']['properties']['next_actions']['items']['properties']['kind']
            kind['enum'] = [value for value in kind['enum'] if value != 'search_web']
    return tools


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



class Loop:
    def __init__(self, ports): self.ports=ports

    async def run(self,workspace_id,conversation_id,user_message,*,context,cancel,deadline,turn=None,observation=None):
        from .turn_state import TurnState, BudgetedPorts
        turn = turn or TurnState(deadline=deadline,cancel=cancel)
        start=time.monotonic(); seq=0; widgets=[]; cost=0; known=True; first_widget=None
        scope=source=analysis=scope_check=None
        available=None
        def event(kind,data,part):
            nonlocal seq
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
            question=user_message['message']['text'] if user_message.get('message') else ''
            from .skill_dispatch import DISPATCH
            from railway_engine.runtime.routing.capabilities import describe
            if user_message.get('action') is not None:
                from railway_engine.skills.registry import default_registry
                from railway_engine.skills.selection import Selection
                registry=default_registry()
                choice=Selection(registry.active['statistics'],registry.digest,'statistics','direct','statistics.chip')
            else:
                choice = select(user_message)
            if choice.route == 'statistics':
                from .statistics_turn import run_statistics
                ports=BudgetedPorts(self.ports,turn)
                skill_run=await bind_run(ports,context,SkillRun(choice))
                async with aclosing(run_statistics(ports,user_message,context,turn=turn,
                        skill_run=skill_run,observation=observation)) as stream:
                    async for update in stream:
                        yield update
                return
            skill_run = await bind_run(self.ports, context, SkillRun(choice))
            deadline = min(deadline, self.ports.deadline)
            handler = DISPATCH.get(choice.route)
            if handler is not None:
                async with aclosing(handler(self.ports, user_message, context, cancel, deadline, skill_run, event, start)) as stream:
                    async for update in stream:
                        yield update
                return
        except (TurnFailure,TimeoutError,ValueError,KeyError,TypeError,ValidationError,httpx.HTTPError,psycopg.Error) as exc:
            logging.getLogger(__name__).debug("Turn stopped", exc_info=True)
            reason=exc.code if isinstance(exc,(TurnFailure,ScopeError)) else ('CANCELLED' if cancel.is_set() else 'TIMEOUT') if isinstance(exc,TimeoutError) else "CHECK_FAILED"
            status="cancelled" if reason=="CANCELLED" else "partial" if widgets or reason in ("TIMEOUT","BUDGET_REACHED","NO_PROGRESS") else "failed" if reason in ("MODEL_UNAVAILABLE","TOOL_UNAVAILABLE","CONFIGURATION_MISSING","MODEL_UNQUALIFIED","USAGE_UNKNOWN") else "refused"
            if status in ("partial","refused"):
                answer=local_answer(status,"budget_reached" if reason in ("TIMEOUT","BUDGET_REACHED") else "no_progress" if reason=="NO_PROGRESS" else None,
                    widgets,("Checked work is retained. " if widgets else "")+(str(exc) if isinstance(exc,(TurnFailure,ScopeError)) else "The proposed answer failed the implemented checks."))
                from railway_engine.skills.explain_change.legacy import SubjectChoice
                if isinstance(exc,(MissingScope,SubjectChoice)):
                    answer.update(answer_type='clarification',limitations=[str(exc)])
                yield event("data-answer",answer,"a:"+run_id)
        yield event("data-run",dict(status=status,finish_reason=reason,widget_ids=[r["widget_id"] for r in widgets],
            latency_ms=int((time.monotonic()-start)*1000),first_widget_ms=first_widget,spend_micros=cost if known else None,budget="settled" if known else "reserved"),"r:"+run_id)


async def run_turn(workspace_id: str, conversation_id: str, user_message: StreamChatRequest, *, context: RequestContext,
                   cancel: asyncio.Event, deadline: float, model_options=None, evaluation_policy=None,
                   observation_sink: ObservationCallback | None = None) -> AsyncIterator[StreamEvent]:
    if evaluation_policy is not None:
        from .policy import EvaluationPolicy
        if not isinstance(evaluation_policy,EvaluationPolicy):raise ValueError('internal evaluation policy required')
    from .turn_state import TurnState
    from .observation import ObservationBuilder
    from railway_engine.ask.observations import ObservationSink
    turn=TurnState(deadline=deadline,cancel=cancel)
    deadline=turn.deadline
    sink=ObservationSink(observation_sink)
    observation=ObservationBuilder(context['agent_run_id'],turn,
        heard=user_message['message']['text'] if user_message.get('message') else [])
    started=False
    reason='INTERNAL_ERROR'
    complete=False
    try:
        guard_request(workspace_id, conversation_id, user_message, context)
        port_factory = open_ports
        if user_message.get('action') is not None or (user_message.get('message') and select(user_message).route == 'explanation'):
            # Chips are admitted through data-only connections before any
            # qualification, gateway construction, or model budget setup.
            from .ports import open_explanation_ports
            port_factory = open_explanation_ports
        async with port_factory(context,cancel,deadline,**({'model_options':model_options} if model_options is not None else {}),
                                observation_sink=sink) as ports:
            ports.evaluation_policy=evaluation_policy
            started=True
            async with aclosing(Loop(ports).run(workspace_id,conversation_id,user_message,
                    context=context,cancel=cancel,deadline=deadline,turn=turn,observation=observation)) as stream:
                async for event in stream:
                    observation.event(event)
                    if event['type']=='data-run':
                        reason=event['data']['finish_reason']
                        complete=True
                    yield event
    except (TurnFailure,ValueError,KeyError,OSError,psycopg.Error) as exc:
        if started: raise
        reason=exc.code if isinstance(exc,TurnFailure) else 'CONFIGURATION_MISSING'
        if reason in ('MODEL_UNAVAILABLE','MODEL_UNQUALIFIED','CONFIGURATION_MISSING'):
            notice=turn.event('data-progress',dict(operation_id=context['agent_run_id'],tool_call_id=None,slot_id=None,
                stage='analysis',status='failed',label='The analysis model is unavailable. Saved options do not need the model.',
                elapsed_ms=turn.elapsed_ms,completed=None,total=None,placement=None),'op:'+context['agent_run_id'])
            observation.event(notice)
            yield notice
        terminal=turn.event('data-run',dict(status='failed',finish_reason=reason,widget_ids=[],
            latency_ms=turn.elapsed_ms,first_widget_ms=None,spend_micros=None if getattr(exc,'unresolved_attempt_id',None) else 0,
            budget='reserved' if getattr(exc,'unresolved_attempt_id',None) else 'settled'),'r:'+context['agent_run_id'])
        observation.event(terminal)
        complete=True
        yield terminal
    except (GeneratorExit,asyncio.CancelledError):
        cancel.set()
        reason='CANCELLED'
        raise
    finally:
        observation.finish(reason,sink=sink,complete=complete)


def guard_request(workspace_id, conversation_id, request, context):
    """Admission checks shape and identity only; it never interprets words."""
    try:
        validator('schema/request-context.schema.json').validate(context)
        validator('schema/stream.schema.json#/$defs/ChatRequest').validate(request)
    except ValidationError:
        raise TurnFailure('INVALID_ARGUMENT', 'The request does not match the chat contract.') from None
    if (context['workspace_id'] != workspace_id or context['conversation_id'] != conversation_id
            or request['conversation_id'] != conversation_id):
        raise TurnFailure('SCOPE_MISMATCH', 'Request scope differs from the admitted run.')
    if request.get('message') is not None and not request['message']['text'].strip():
        raise TurnFailure('INVALID_ARGUMENT', 'Enter a question or choose a saved action.')
