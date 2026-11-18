"""Explicit route scripts for existing executor fixtures, never text matching."""
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4


def fixture_selection(skill_id):
    """A direct legacy-attribution fixture, not a production text selector."""
    from railway_engine.skills.registry import default_registry
    from railway_engine.skills.selection import Selection
    from railway_engine.runtime.routing.model import route_name
    registry=default_registry()
    return Selection(registry.skills[skill_id],registry.digest,route_name(skill_id),'direct','fixture')


def routed_ports(ports, skill_id, *, second_choice=None, evidence=('statistics','documents')):
    """Prepend a provider result; preserve the original executor fake unchanged."""
    original = ports.complete
    gateway = getattr(ports, 'gateway', None)
    if gateway is None:
        gateway = SimpleNamespace()
        ports.gateway = gateway
    gateway.routing_qualified = gateway.planning_qualified = True
    gateway.profile = SimpleNamespace(capabilities=dict(named_tool_choice=True,tool_calling=True))
    ports.route_calls = []

    async def complete(messages, tools, ctx, step, **kwargs):
        if kwargs.get('phase') == 'route':
            assert kwargs == dict(phase='route',tool_choice='route_decision')
            assert [tool['name'] for tool in tools] == ['route_decision']
            assert skill_id in tools[0]['parameters']['properties']['skill_id']['enum']
            ports.route_calls.append(deepcopy(messages))
            return dict(model_attempt_id=str(uuid4()),cost={'settled':0},tool_call=dict(call_id=str(uuid4()),
                name='route_decision',arguments=dict(skill_id=skill_id,second_choice=second_choice,lookups=[])))
        return await original(messages,tools,ctx,step,**kwargs)

    ports.complete = complete
    if not hasattr(ports, 'routing_availability'):
        async def availability(ctx):return {key:True for key in evidence}
        ports.routing_availability = availability
    if not hasattr(ports, 'planning_context'):
        async def planning_context(ctx):return SimpleNamespace(lookup_sha256='a'*64)
        ports.planning_context = planning_context
    return ports
