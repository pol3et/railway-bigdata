"""Native lookup is a strict typed plan; no lookup phrase parser remains."""
import pytest
from railway_engine.ask.wire import encode_ask,decode_plan_call
from tests.engine.SS.fixtures import ask_value

@pytest.mark.parametrize('geo,period,frequency',[('AT','2014','A'),('HU','2023-Q2','Q')])
def test_request_lookup(geo,period,frequency):
    value=ask_value(geos=(geo,),first=period,last=period,frequency=frequency)
    result=decode_plan_call('submit_plan',dict(ask=encode_ask(value),patch=None,base_ref=None))['ask']
    assert result['steps']==[] and result['outputs']==[{'show':'series'}]
    assert result['period']['from']==result['period']['to']==period
    assert result['frequency']['value']==frequency and result['geos'][0]['id']==geo

@pytest.mark.parametrize('period',['2014-Q0','2014-Q5','2014-01','2014-Q1-Q2'])
def test_request_rejects_malformed_native_period(period):
    from railway_engine.ask.compile import compile_ask,CompileError
    from tests.engine.AP.fixtures import snapshot
    value=ask_value(geos=('AT',),first=period,last=period)
    with pytest.raises((ValueError,CompileError)):
        compile_ask(value,snapshot(),question='rail.passenger_km AT '+period)
