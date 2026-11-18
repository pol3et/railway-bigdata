"""The scripted demo uses the same forced routing boundary as hosted turns."""
from railway_engine.models.composition import scripted_profile
from railway_engine.models.gateway import validate_tool_result
from railway_engine.models.transport import build_request
from railway_engine.runtime.routing.model import route_schema
from railway_engine.ask.wire import plan_tools
from tests.engine.RL.smoke_cli import ScriptedTransport


def test_scripted_demo_routes_before_its_statistics_executor():
    transport = ScriptedTransport('scripted')
    profile = scripted_profile()
    route = dict(name='route_decision', description='Choose a skill', strict=True,
                 parameters=route_schema(('statistics', 'refusal')))
    reply = transport(profile, build_request(profile, [{'role': 'user', 'content': 'Synthetic question'}],
                                            [route], None, None, 2048, 'route_decision'))
    validate_tool_result(reply, [route], 'route_decision', None)
    assert reply['tool_call']['arguments'] == dict(skill_id='statistics', second_choice=None, lookups=[])
    assert transport.model.calls == 0
    tools = plan_tools(phase='lookup')
    reply = transport(profile, build_request(profile, [], tools, None, None, 2048, 'required'))
    validate_tool_result(reply, tools, 'required', None)
    assert reply['tool_call']['name'] == 'catalogue_search'
    assert transport.model.calls == 1
    tools = plan_tools()
    reply = transport(profile, build_request(profile, [], tools, None, None, 2048, 'required'))
    validate_tool_result(reply, tools, 'required', None)
    assert reply['tool_call']['name'] == 'submit_plan'
    assert transport.model.calls == 2
