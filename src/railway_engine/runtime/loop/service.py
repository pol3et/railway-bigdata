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
from railway_engine.skills.run import SkillRun, bind_run
from .ports import TurnFailure, open_ports
from .limitations import statistics_ineligibility, statistics_limitation, limitation_answer
from railway_engine.statistics.types import ScopeError, MissingScope

TOOL_NAMES=("catalog_search","stats_query","record_get","analyze","render_widget","final_answer")
TOOL_DESCRIPTIONS={
    'catalog_search':'Find accepted railway metrics. Use kind metrics and limit at most 8; follow next_cursor for another page.',
    'stats_query':'Read native country series from frozen published observations; use the returned metric and binding IDs. No rollups or publisher substitution.',
    'record_get':'Read an exact frozen source record by its recorded ID.',
    'analyze':'Calculate difference or percent_change between periods through the exact executor. Use the stats_query handle; never calculate values yourself.',
    'render_widget':'Draft a checked stats_query view: key_number for a native lookup, line after comparison analysis. Adding it to saved work requires a person to accept its preview. Use title null.',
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
            # Statistics presentation metadata is written only by checked host
            # publication. Legacy model tools retain their closed wire shape.
            properties = tool['parameters']['properties']
            for field in ('limitation', 'summary', 'gap_offers', 'linked_view', 'unheld_measure'):
                properties.pop(field, None)
            properties['coverage']['items']['properties'].pop('gap', None)
            properties['coverage']['maxItems'] = 100
            tool['parameters'].pop('x-optional', None)
            tool['parameters'].pop('x-version', None)
            properties['coverage']['items'].pop('x-optional', None)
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
    return dict(result=result, metadata={k: metadata[k] for k in ('railway/claims', 'railway/case_sources') if k in metadata})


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
        from .observation import ObservationBuilder
        from railway_engine.skills.registry import default_registry
        from railway_engine.skills.continuations import typed_selection
        from railway_engine.runtime.routing.model import select, routing_facts, switch_selection
        from .skill_dispatch import DISPATCH
        from .statistics_turn import run_statistics
        turn = turn or TurnState(deadline=deadline,cancel=cancel,model_limit=20,tool_limit=16)
        owns_observation = observation is None
        observation = observation or ObservationBuilder(context['agent_run_id'],turn,
            heard=user_message['message']['text'] if user_message.get('message') else [])
        ports = self.ports if isinstance(self.ports,BudgetedPorts) else BudgetedPorts(self.ports,turn)
        ports.turn_observation = observation
        ports.statistics_limitation = None
        reason, complete = 'INTERNAL_ERROR', False
        routed = None
        choice = None

        async def bind_choice(selected, ctx):
            nonlocal choice
            choice=selected
            if choice.skill.id in ('statistics','refusal'):
                turn.narrow_limits(6,8)
            observation.record['skill_id'] = observation.record['skill_id'] or choice.skill.id
            current=getattr(ports,'skill_run',None)
            if current is not None and current.selection==choice:
                return current
            return await bind_run(ports,ctx,SkillRun(choice))

        async def dispatch(choice, ctx):
            skill_run = await bind_choice(choice,ctx)
            if choice.route in ('statistics','unavailable'):
                async with aclosing(run_statistics(ports,user_message,ctx,turn=turn,skill_run=skill_run,
                        observation=observation,second_choice=routed.second_choice if routed and not turn.switches else None,
                        route_lookups=routed.lookups if routed else (),switch=switch)) as stream:
                    async for update in stream:
                        yield update
            else:
                handler=DISPATCH.get(choice.route)
                if handler is None:
                    raise TurnFailure('UNSUPPORTED_FEATURE','This skill has no executor.')
                offset=turn.elapsed_ms
                # Legacy handlers own local events; the shared turn assigns the
                # durable order and total spend at their one dispatch boundary.
                def local_event(kind,data,part):
                    return dict(seq=1,type=kind,data=data,part_id=part)
                emitted = False
                try:
                    async with aclosing(handler(ports,user_message,ctx,cancel,turn.deadline,skill_run,local_event,time.monotonic())) as stream:
                        async for update in stream:
                            emitted = True
                            yield turn.delegated_event(update,offset_ms=offset)
                except ScopeError as exc:
                    policy = skill_run.skill.manifest.get('scope_fallback', {})
                    target = routed.second_choice if routed else None
                    if (emitted or user_message['selection'] or turn.switches
                            or exc.code not in policy.get('errors', []) or target not in policy.get('skills', [])):
                        raise
                    # An unresolved binder is not a semantic finding. Let the
                    # recorded planner interpret the original request against
                    # its catalogue; retain the same turn and all budgets.
                    observation.failed_check('explanation_scope', exc.code)
                    index = turn.tool('wrong_skill')
                    ctx = await ports.record(ctx, 0, 'wrong_skill', {'skill_id':target})
                    turn.tool_result(index, 'completed')
                    async with aclosing(switch(target, ctx)) as stream:
                        async for update in stream:
                            yield update

        async def switch(target, ctx):
            if routed is None:
                raise TurnFailure('INVALID_MODEL_OUTPUT','No recorded second choice exists.')
            facts=await routing_facts(ports,ctx,user_message)
            ports.statistics_limitation=statistics_ineligibility(default_registry(),facts)
            choice=switch_selection(routed,target,registry=default_registry(),facts=facts)
            turn.switch(target)
            async with aclosing(dispatch(choice,ctx)) as stream:
                async for update in stream:
                    yield update

        try:
            guard_request(workspace_id,conversation_id,user_message,context)
            ports.check()
            registry=default_registry()
            choice=typed_selection(user_message,registry=registry)
            if choice is None:
                facts=await routing_facts(ports,context,user_message)
                from .references import conversation_references
                references, origins = await conversation_references(ports,user_message,context,turn=turn)
                ports.conversation_references = references
                ports.conversation_origins = origins
                ports.statistics_limitation=statistics_ineligibility(registry,facts)
                routed=await select(user_message,ports=ports,context=context,registry=registry,facts=facts,
                                    turn=turn,observation=observation,on_selection=bind_choice)
                choice, context=routed.selection,routed.context
            async with aclosing(dispatch(choice,context)) as stream:
                async for update in stream:
                    observation.event(update)
                    if update['type']=='data-run':
                        reason, complete=update['data']['finish_reason'],True
                    yield update
            if not complete:
                raise TurnFailure('CHECK_FAILED','The selected skill did not terminate.')
        except (GeneratorExit,asyncio.CancelledError):
            if not complete:
                cancel.set()
                reason='CANCELLED'
            raise
        except (TurnFailure,TimeoutError,ValueError,KeyError,TypeError,ValidationError,httpx.HTTPError,psycopg.Error) as exc:
            detail = getattr(exc, 'failure_detail', None)
            if detail is not None:
                observation.failed_check('model_call', detail['exception_class']+': '+detail['message'])
            logging.getLogger(__name__).debug('Turn stopped: %s', type(exc).__name__)
            reason=exc.code if isinstance(exc,(TurnFailure,ScopeError)) else 'TIMEOUT' if isinstance(exc,TimeoutError) else 'CHECK_FAILED'
            if reason == 'APPROVAL_REQUIRED':
                notice = turn.event('data-run',dict(status='awaiting_approval',finish_reason=reason,widget_ids=[],
                    latency_ms=turn.elapsed_ms,first_widget_ms=None,spend_micros=turn.cost,
                    budget='reserved' if turn.cost is None else 'settled'),'r:'+context['agent_run_id'])
                observation.event(notice)
                complete = True
                yield notice
                return
            status='cancelled' if reason=='CANCELLED' else 'failed'
            if choice is not None and reason not in ('CANCELLED','MODEL_UNAVAILABLE','MODEL_UNQUALIFIED','BUDGET_EXHAUSTED',
                    'CONFIGURATION_MISSING','USAGE_UNKNOWN','TOOL_UNAVAILABLE','STORAGE_UNAVAILABLE'):
                status='partial' if reason in ('TIMEOUT','BUDGET_REACHED') else 'refused'
            from railway_engine.skills.explain_change.legacy import SubjectChoice
            limitation=statistics_limitation(reason)
            if limitation:
                notice=turn.event('data-answer',limitation_answer(limitation,status=status),'a:'+context['agent_run_id'])
                observation.event(notice)
                yield notice
            elif status in ('refused','partial'):
                answer=local_answer(status,'budget_reached' if reason in ('TIMEOUT','BUDGET_REACHED') else None,[],
                    str(exc) if isinstance(exc,(TurnFailure,ScopeError)) else 'The proposed answer failed the implemented checks.')
                if isinstance(exc,(MissingScope,SubjectChoice)):
                    answer['answer_type']='clarification'
                clarification=turn.event('data-answer',answer,'a:'+context['agent_run_id'])
                observation.event(clarification)
                yield clarification
            else:
                notice=turn.event('data-progress',dict(operation_id=context['agent_run_id'],tool_call_id=None,slot_id=None,
                    stage='analysis',status='failed',label=str(exc)[:200] if isinstance(exc,TurnFailure) else 'The requested turn failed its checks.',
                    elapsed_ms=turn.elapsed_ms,completed=None,total=None,placement=None),'op:'+context['agent_run_id'])
                observation.event(notice)
                yield notice
            terminal=turn.event('data-run',dict(status=status,finish_reason=reason,widget_ids=[],
                latency_ms=turn.elapsed_ms,first_widget_ms=None,spend_micros=turn.cost,
                budget='reserved' if turn.cost is None else 'settled'),'r:'+context['agent_run_id'])
            observation.event(terminal)
            complete=True
            yield terminal
        finally:
            if owns_observation:
                observation.finish(reason,sink=getattr(ports,'observe',None),complete=complete)


async def run_turn(workspace_id: str, conversation_id: str, user_message: StreamChatRequest, *, context: RequestContext,
                   cancel: asyncio.Event, deadline: float, model_options=None, evaluation_policy=None,
                   observation_sink: ObservationCallback | None = None) -> AsyncIterator[StreamEvent]:
    if evaluation_policy is not None:
        from .policy import EvaluationPolicy
        if not isinstance(evaluation_policy,EvaluationPolicy):raise ValueError('internal evaluation policy required')
    from .turn_state import TurnState
    from .observation import ObservationBuilder
    from railway_engine.ask.observations import ObservationSink
    turn=TurnState(deadline=deadline,cancel=cancel,model_limit=20,tool_limit=16)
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
        if user_message.get('action') is not None:
            # Chips are admitted through data-only connections before any
            # qualification, gateway construction, or model budget setup.
            from .ports import open_explanation_ports
            port_factory = open_explanation_ports
        async with port_factory(context,cancel,deadline,**({'model_options':model_options} if model_options is not None else {}),
                                observation_sink=sink) as ports:
            ports.evaluation_policy=evaluation_policy
            started=True
            async with aclosing(Loop(ports).run(workspace_id,conversation_id,user_message,context=context,cancel=cancel,deadline=deadline,turn=turn,observation=observation)) as stream:
                async for event in stream:
                    observation.event(event)
                    if event['type']=='data-run':
                        reason=event['data']['finish_reason']
                        complete=True
                    yield event
    except (TurnFailure,ValueError,KeyError,OSError,psycopg.Error) as exc:
        if started: raise
        reason=exc.code if isinstance(exc,TurnFailure) else 'CONFIGURATION_MISSING'
        limitation=statistics_limitation(reason)
        if limitation:
            notice=turn.event('data-answer',limitation_answer(limitation),'a:'+context['agent_run_id'])
            observation.event(notice)
            yield notice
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
        if not complete:
            cancel.set()
            reason='CANCELLED'
        raise
    finally:
        observation.finish(reason,sink=getattr(ports,'observe',sink) if started else sink,complete=complete)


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
