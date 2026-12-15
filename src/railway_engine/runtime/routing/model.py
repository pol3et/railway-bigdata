"""One forced routing call over structurally eligible registry cards.

No source content or language classifier participates in admission. The same
narrowed schema is sent to the provider and checked by the host afterwards.
"""
from copy import deepcopy
from dataclasses import dataclass, field, replace
import json
from hashlib import sha256

from jsonschema import Draft202012Validator, ValidationError

from railway_engine.skills.selection import Selection
from railway_engine.runtime.loop.ports import TurnFailure
from .service import ROOT, router_messages, selected_chart


@dataclass(frozen=True)
class RoutingFacts:
    widgets: tuple = ()
    evidence: frozenset[str] = frozenset()
    network: frozenset[str] = frozenset()
    model: frozenset[str] = frozenset()


async def routing_facts(ports, context, request):
    widgets = []
    kinds = json.loads((ROOT / 'contracts/schema/selection.schema.json').read_text())['properties']['kind']['enum']
    for pin in request['selection']:
        ports.check()
        full = await ports.widget(context, pin['widget_id'], None)
        ports.check()
        if not full.get('ok'):
            raise TurnFailure('SCOPE_MISMATCH', 'The selected widget is unavailable in this request scope.')
        if (full['spec']['version'] != pin['version']
                or full['presentation']['render_hash'] != pin['render_hash']):
            raise TurnFailure('STALE_VERSION', 'The selected widget changed. Select its current version.')
        if pin.get('kind') not in kinds:
            raise TurnFailure('INVALID_ARGUMENT', 'The selected context has an invalid kind.')
        widget = {key: pin[key] for key in ('widget_id','version','render_hash','kind')}
        chart = selected_chart(full)
        if chart is not None:
            widget['chart'] = chart
        widgets.append(widget)
    available = await ports.routing_availability(context)
    capabilities = getattr(getattr(ports.gateway, 'profile', None), 'capabilities', {})
    model = set()
    if capabilities.get('named_tool_choice') is True and capabilities.get('tool_calling') is True:
        model.add('named_tools')
    if getattr(ports.gateway, 'planning_qualified', False):
        model.add('forced_plan')
    # Paid network actions require their saved offer/click path. A free-text
    # turn never acquires the web capability merely because a service is up.
    ports.check()
    return RoutingFacts(tuple(widgets), frozenset(k for k in ('statistics','documents') if available.get(k) is True),
                        frozenset(), frozenset(model))


def eligible_skills(registry, facts):
    if 'refusal' not in registry.active:
        raise ValueError('Routing requires an active refusal skill')
    result = []
    for skill in sorted(registry.active.values(), key=lambda s: s.id):
        requires = skill.manifest['requires']
        selection = requires['selection']
        if selection == 'none' and facts.widgets:
            continue
        if selection == 'widget':
            # A citation click is answer context, not saved-widget edit intent.
            if len(facts.widgets) != 1 or facts.widgets[0].get('kind') != 'widget':
                continue
        if not set(requires['evidence']) <= facts.evidence:
            continue
        if requires['network'] != 'none' and requires['network'] not in facts.network:
            continue
        if not set(requires['model']) <= facts.model:
            continue
        result.append(skill)
    if not result:
        raise ValueError('No eligible routing skills')
    return tuple(result)


def route_schema(skill_ids):
    ids = list(skill_ids)
    if not ids or len(set(ids)) != len(ids) or not all(isinstance(i, str) and i for i in ids):
        raise ValueError('Routing needs unique skill IDs')
    contract = json.loads((ROOT / 'contracts/tools/route_decision.model.schema.json').read_text())
    schema = {key: value for key, value in contract.items() if key not in ('$schema', '$id', 'title')}
    schema['properties']['skill_id']['enum'] = ids
    schema['properties']['second_choice']['enum'] = [*ids, None]
    Draft202012Validator.check_schema(schema)
    return schema


def routing_schema_sha256():
    # Qualification covers the wire shape; the profile separately pins cards.
    return sha256(json.dumps(route_schema(('statistics','refusal')), sort_keys=True,
                             separators=(',', ':')).encode()).hexdigest()


def decode_route(arguments, skill_ids, *, normalizations=None, normalize_redundant_second_choice=False):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('Duplicate JSON key')
            value[key] = item
        return value
    if isinstance(arguments, str):
        if len(arguments) > 10000:
            raise ValueError('Oversized routing response')
        arguments = json.loads(arguments, object_pairs_hook=unique)
    Draft202012Validator(route_schema(skill_ids)).validate(arguments)
    signatures = [(item['kind'], item['text']) for item in arguments['lookups']]
    if len(set(signatures)) != len(signatures):
        raise ValueError('Duplicate lookup')
    result = deepcopy(arguments)
    if result['second_choice'] == result['skill_id']:
        if not normalize_redundant_second_choice:
            raise ValueError('Redundant second choice')
        if normalizations is not None:
            normalizations.append(dict(field='second_choice', code='REDUNDANT_SECOND_CHOICE',
                                       original=result['second_choice'], normalized=None))
        result['second_choice'] = None
    return result


@dataclass
class RouteResult:
    selection: Selection
    second_choice: str | None
    context: dict
    lookups: list = field(default_factory=list)
    reply: dict = field(default_factory=dict)
    normalizations: list = field(default_factory=list)


def switch_selection(result, skill_id, *, registry, facts):
    primary = result.selection
    if (primary.chain_index or result.second_choice is None or skill_id != result.second_choice
            or primary.shortlist != (primary.skill.id, skill_id)):
        raise TurnFailure('INVALID_MODEL_OUTPUT', 'Only the recorded second choice may follow once.')
    if primary.registry_digest != registry.digest:
        raise TurnFailure('STALE_VERSION', 'The pinned skill registry changed.')
    if skill_id not in {skill.id for skill in eligible_skills(registry, facts)}:
        raise TurnFailure('UNAVAILABLE', 'The second choice no longer meets its requirements.')
    return replace(primary, skill=registry.skills[skill_id], route=route_name(skill_id), rule='wrong_skill', chain_index=1)


def route_name(skill_id):
    # Executor identity, never a classifier of the question.
    return {'statistics':'statistics','stats-lookup':'statistics','stats-compare':'statistics',
            'source-inspect':'sources','capabilities':'capability','explain-change':'explanation',
            'widget-edit':'edit','widget-undo':'edit','document-question':'document',
            'project-finding':'project','refusal':'unavailable'}.get(skill_id, skill_id)


async def select(request, *, ports, context, registry, facts, turn=None, observation=None, on_selection=None):
    phase = None
    catalogue = None
    if observation is not None:
        if turn is None:
            raise ValueError('Routing observation requires the cumulative turn')
        catalogue = await ports.planning_context(context)
        started, before = turn.elapsed_ms, len(turn.models)
        phase = dict(phase='route', attempt=before+1, tool_name='route_decision', model_attempt_id=None,
            lookup_sha256=catalogue.lookup_sha256, snapshot_sha256=None, pipeline_sha256=None,
            rule_digest=registry.digest, accepted=False, violation_codes=[], elapsed_ms=0, cost_micro_usd=None)
        observation.record['pins']['catalogue'] = catalogue.lookup_sha256
    try:
        result = await _select(request, ports=ports, context=context, registry=registry, facts=facts,
                               turn=turn, phase=phase, on_selection=on_selection, catalogue=catalogue)
        if observation is not None:
            observation.record['lookups'].extend(deepcopy(result.lookups))
            for change in result.normalizations:
                observation.record.setdefault('checks', []).append(dict(id='route.normalization', passed=True,
                    reason=json.dumps(change, sort_keys=True), evidence_refs=[]))
        return result
    except BaseException as exc:
        if phase is not None:
            phase['violation_codes'] = [getattr(exc, 'code', 'CHECK_FAILED')]
            receipt = getattr(exc, 'model_cost', None)
            if receipt is not None:
                phase['cost_micro_usd'] = receipt.get('settled')
        raise
    finally:
        if phase is not None and len(turn.models) > before:
            phase['model_attempt_id'] = turn.models[-1]['attempt_id']
            phase['elapsed_ms'] = turn.elapsed_ms-started
            observation.record['phases'].append(phase)


async def _select(request, *, ports, context, registry, facts, turn=None, phase=None, on_selection=None, catalogue=None):
    question = request['message']['text']
    if not isinstance(question, str) or not question.strip() or len(question) > 20000:
        raise TurnFailure('INVALID_ARGUMENT', 'A nonempty bounded question is required.')
    skills = eligible_skills(registry, facts)
    ids = tuple(s.id for s in skills)
    definitions = [dict(name='route_decision', description='Choose an available skill and optional catalogue lookups.',
                        parameters=route_schema(ids), strict=True)]
    from .service import routing_catalogue
    inventory = routing_catalogue(getattr(catalogue, 'catalogue', {}))
    messages = router_messages(question, task=context.get('task'), selection=facts.widgets, skills=skills,
                              references=getattr(ports,'conversation_references',()), catalogue=inventory)
    # Fail before BudgetedPorts reserves a model slot. A stale route-schema
    # qualification made no provider attempt and must not invent a paid receipt.
    if getattr(getattr(ports, 'gateway', None), 'routing_qualified', False) is not True:
        raise TurnFailure('MODEL_UNQUALIFIED', 'Routing requires current forced-route qualification.')
    ports.routing_registry_digest = registry.digest
    reply = await ports.complete(messages, definitions, context, 0, phase='route', tool_choice='route_decision')
    if not isinstance(reply, dict):
        raise TurnFailure('INVALID_MODEL_OUTPUT', 'The model returned no structured route receipt.')
    if phase is not None:
        phase['cost_micro_usd'] = reply.get('cost', {}).get('settled')
    if reply.get('cost', {}).get('settled') is None:
        raise TurnFailure('USAGE_UNKNOWN', 'Provider usage is incomplete; the reservation is retained.')
    call = reply.get('tool_call')
    if (not isinstance(call, dict) or reply.get('tool_calls') or call.get('name') != 'route_decision'
            or not isinstance(call.get('call_id'), str) or not call['call_id']):
        raise TurnFailure('INVALID_MODEL_OUTPUT', 'Routing requires exactly one route_decision call.')
    normalizations = []
    try:
        args = decode_route(call.get('arguments'), ids, normalizations=normalizations,
                            normalize_redundant_second_choice=True)
    except (ValueError, TypeError, ValidationError):
        raise TurnFailure('INVALID_MODEL_OUTPUT', 'The route decision does not match its contract.') from None
    index = turn.tool('route_decision') if turn is not None else None
    ctx = await ports.record(context, 0, 'route_decision', args)
    if turn is not None:
        turn.tool_result(index, 'completed')
    shortlist = (args['skill_id'],) + ((args['second_choice'],) if args['second_choice'] else ())
    selection = Selection(registry.skills[args['skill_id']], registry.digest, route_name(args['skill_id']),
                          'model', 'route_decision', shortlist=shortlist)
    result = RouteResult(selection, args['second_choice'], ctx, reply=reply, normalizations=normalizations)
    if phase is not None:
        phase['accepted'] = True
    if on_selection is not None:
        await on_selection(selection,ctx)
    if args['lookups']:
        arguments = dict(lookups=args['lookups'])
        ctx = await ports.record(ctx, 0, 'catalogue_search', arguments)
        found = await ports.catalogue_lookup(ctx, 'catalogue_search', arguments)
        result.context = ctx
        result.lookups.append(dict(tool_name='catalogue_search', arguments=arguments, result=found))
    return result
