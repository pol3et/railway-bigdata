import pytest
from railway_engine.ask.wire import encode_ask, decode_plan_call, plan_tools
from .fixtures import ask
from .test_arithmetic_compile import POLICY


def test_arithmetic_strict_round_trip_and_sum_not_offered():
    a=ask(); a['steps']=[{'op':'geo_difference','left':{'source':{'kind':'native','index':0},'geo':'HU'},'right':{'source':None,'geo':'AT'}}]
    payload={'ask':encode_ask(a),'patch':None,'base_ref':None}
    assert decode_plan_call('submit_plan',payload)['ask']==a
    tools=plan_tools(POLICY.operations)
    def visit(node,depth=0):
        if not isinstance(node,dict): return
        assert not {'oneOf','allOf','not','if'} & set(node)
        depth+=node.get('type') in ('object','array')
        assert depth<=10
        if node.get('type')=='object':
            assert node['additionalProperties'] is False
            assert set(node['required'])==set(node['properties'])
            p=node['properties']
            assert not (p.get('op',{}).get('enum')==['aggregate'] and p.get('fn',{}).get('enum')==['sum'])
        for child in node.get('properties',{}).values(): visit(child,depth)
        if 'items' in node: visit(node['items'],depth)
        for child in node.get('anyOf',[]): visit(child,depth)
    for tool in tools: visit(tool['parameters'])


def test_scoped_measure_round_trip_in_nested_alternative():
    from .test_arithmetic_compile import annual_quarterly_ask
    a=annual_quarterly_ask()
    a['assumptions']=[{'code':'EXAMPLE','text':'Synthetic example','material':False,
                       'alternative':{'measures':a['measures']}}]
    call={'ask':encode_ask(a),'patch':None,'base_ref':None}
    assert decode_plan_call('submit_plan',call)['ask']==a
