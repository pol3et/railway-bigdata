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
from .service import router_messages


@dataclass(frozen=True)
class RoutingFacts:
    widgets: tuple = ()
    evidence: frozenset[str] = frozenset()
    network: frozenset[str] = frozenset()
    model: frozenset[str] = frozenset()


def eligible_skills(registry, facts):
    if 'refusal' not in registry.active:
        raise ValueError('Routing requires an active refusal skill')
    result = []
    for skill in sorted(registry.active.values(), key=lambda s: s.id):
        requires = skill.manifest['requires']
        selection = requires['selection']
        if selection == 'none' and facts.widgets:
            continue
        if selection == 'widget' and len(facts.widgets) != 1:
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
    schema = dict(type='object', additionalProperties=False,
        properties=dict(skill_id=dict(type='string', enum=ids),
            second_choice=dict(type=['string', 'null'], enum=[*ids, None]),
            lookups=dict(type='array', minItems=0, maxItems=8, items=dict(type='object', additionalProperties=False,
                properties=dict(text=dict(type='string', minLength=1, maxLength=240),
                                kind=dict(type='string', enum=['metric','geo','geo_set','publisher'])),
                required=['text','kind']))), required=['skill_id','second_choice','lookups'])
    Draft202012Validator.check_schema(schema)
    return schema


def routing_schema_sha256():
    # Qualification covers the wire shape; the profile separately pins cards.
    return sha256(json.dumps(route_schema(('statistics','refusal')), sort_keys=True,
                             separators=(',', ':')).encode()).hexdigest()


def decode_route(arguments, skill_ids):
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
    if arguments['second_choice'] == arguments['skill_id']:
        raise ValueError('Second choice must differ from the primary skill')
    signatures = [(item['kind'], item['text']) for item in arguments['lookups']]
    if len(set(signatures)) != len(signatures):
        raise ValueError('Duplicate lookup')
    return deepcopy(arguments)


@dataclass
class RouteResult:
    selection: Selection
    second_choice: str | None
    context: dict
    lookups: list = field(default_factory=list)
    reply: dict = field(default_factory=dict)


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


async def select(request, *, ports, context, registry, facts, turn=None, observation=None):
    question = request['message']['text']
    if not isinstance(question, str) or not question.strip() or len(question) > 20000:
        raise TurnFailure('INVALID_ARGUMENT', 'A nonempty bounded question is required.')
    skills = eligible_skills(registry, facts)
    ids = tuple(s.id for s in skills)
    definitions = [dict(name='route_decision', description='Choose an available skill and optional catalogue lookups.',
                        parameters=route_schema(ids), strict=True)]
    messages = router_messages(question, task=context.get('task'), selection=facts.widgets, skills=skills)
    reply = await ports.complete(messages, definitions, context, 0, phase='route', tool_choice='route_decision')
    if reply.get('cost', {}).get('settled') is None:
        raise TurnFailure('USAGE_UNKNOWN', 'Provider usage is incomplete; the reservation is retained.')
    call = reply.get('tool_call')
    if (not isinstance(call, dict) or reply.get('tool_calls') or call.get('name') != 'route_decision'
            or not isinstance(call.get('call_id'), str) or not call['call_id']):
        raise TurnFailure('INVALID_MODEL_OUTPUT', 'Routing requires exactly one route_decision call.')
    try:
        args = decode_route(call.get('arguments'), ids)
    except (ValueError, TypeError, ValidationError):
        raise TurnFailure('INVALID_MODEL_OUTPUT', 'The route decision does not match its contract.') from None
    index = turn.tool('route_decision') if turn is not None else None
    ctx = await ports.record(context, 0, 'route_decision', args)
    if turn is not None:
        turn.tool_result(index, 'completed')
    shortlist = (args['skill_id'],) + ((args['second_choice'],) if args['second_choice'] else ())
    selection = Selection(registry.skills[args['skill_id']], registry.digest, route_name(args['skill_id']),
                          'model', 'route_decision', shortlist=shortlist)
    result = RouteResult(selection, args['second_choice'], ctx, reply=reply)
    if args['lookups']:
        arguments = dict(lookups=args['lookups'])
        ctx = await ports.record(ctx, 0, 'catalogue_search', arguments)
        found = await ports.catalogue_lookup(ctx, 'catalogue_search', arguments)
        result.context = ctx
        result.lookups.append(dict(tool_name='catalogue_search', arguments=arguments, result=found))
    return result
