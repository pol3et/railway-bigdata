"""Typed full-range plans keep the requested country's published rows and gaps."""
from copy import deepcopy
import pytest
from tests.engine.K.test_catalogue_service import catalogue
from tests.engine.SS.fixtures import ask_value,trusted,question_for
from railway_engine.ask.compile import compile_ask,CompileError


def full_ask(*,metric='rail.passenger_km',frequency='A',geo='AT'):
    value=ask_value(metric=metric,frequency=frequency,geos=(geo,))
    value['period']={'from':None,'to':None,'anchor':'full_range','origin':{'default':'period.full_range'}}
    value['steps']=[];value['outputs']=[{'show':'series'}]
    return value


@pytest.mark.parametrize('metric,geo',[('rail.freight_tonnes','AT'),('rail.freight_tonnes','HU'),
    ('rail.passengers','AT'),('rail.passenger_km','HU')])
def test_no_date_plan_uses_published_default(metric,geo,catalogue):
    value=full_ask(metric=metric,geo=geo)
    plan=compile_ask(value,catalogue.snapshot,question=question_for(value),trusted_context=trusted(value))
    assert plan.period_from and plan.period_to
    assert any(a['code']=='PERIOD_FULL_RANGE' and a['material'] for a in plan.assumptions)


@pytest.mark.parametrize('frequency',['A','Q'])
def test_default_range_uses_requested_country_and_frequency(frequency,catalogue):
    data=deepcopy(catalogue.snapshot)
    binding=next(b for b in data['bindings'] if b['binding_key']==('eurostat.rail_pa_total.mio_pkm' if frequency=='A' else 'eurostat.rail_pa_quartal.mio_pkm'))
    selected=next(s for s in data['series'] if s['dataset_id']==binding['dataset_id'] and s['dimensions']['geo']=='AT' and s['dimensions']['unit']=='MIO_PKM')
    other=next(s for s in data['series'] if s['dataset_id']==binding['dataset_id'] and s['dimensions']['geo']=='HU' and s['dimensions']['unit']=='MIO_PKM')
    row=next(o for o in data['observations'] if o['series_id']==other['id'])
    data['observations'].extend([row|{'period_key':p} for p in (('1990','2025') if frequency=='A' else ('1990-Q1','2025-Q4'))])
    value=full_ask(frequency=frequency)
    plan=compile_ask(value,data,question=question_for(value),trusted_context=trusted(value))
    expected=sorted(o['period_key'] for o in data['observations'] if o['series_id']==selected['id'])
    assert (plan.period_from,plan.period_to)==(expected[0],expected[-1])


def test_full_range_keeps_missing_endpoints_and_interior_gaps(catalogue):
    data=deepcopy(catalogue.snapshot);sid='eurostat.rail_go_total.ths_t:AT'
    row=next(o for o in data['observations'] if o['series_id']==sid)
    data['observations'].extend([row|dict(period_key='2008',has_value=False,value_num=None,value_status=None,missing_reason='suppressed'),
        row|dict(period_key='2013',has_value=False,value_num=None,value_status=None,missing_reason='not_observed')])
    from uuid import uuid5,NAMESPACE_URL
    for item in data['observations']:
        item['record_id']=str(uuid5(NAMESPACE_URL,item['series_id']+item['period_key']))
        item['evidence_id']=str(uuid5(NAMESPACE_URL,'evidence:'+item['record_id']))
        item['value_num']='1' if item['has_value'] else None
        item['value_status']='observed' if item['has_value'] else None
    value=full_ask(metric='rail.freight_tonnes')
    plan=compile_ask(value,data,question=question_for(value),trusted_context=trusted(value))
    assert (plan.period_from,plan.period_to)==('2008','2013')
    assert {m['reason'] for m in plan.coverage['missing']} >= {'suppressed','not_observed'}


@pytest.mark.parametrize('frequency,binding_key,first,last',[
    ('A','eurostat.rail_pa_total.mio_pkm','2010','2011'),('Q','eurostat.rail_pa_quartal.mio_pkm','2010-Q1','2011-Q1')])
def test_full_range_uses_publisher_rows_not_synthetic_padding(frequency,binding_key,first,last,catalogue):
    data=deepcopy(catalogue.snapshot);sid=binding_key+':AT'
    row=next(o for o in data['observations'] if o['series_id']==sid)
    data['captures']=list(data.get('captures',[]))
    for i,p in enumerate(('1990','2025') if frequency=='A' else ('1990-Q1','2025-Q4')):
        record='padding-'+str(i)
        data['observations'].append(row|dict(record_id=record,period_key=p,has_value=False,value_num=None,value_status=None,missing_reason='not_observed'))
        data['captures'].append(dict(record_id=record,selector={'selector_type':'csv_cell','row_ordinal':0}))
    value=full_ask(frequency=frequency)
    plan=compile_ask(value,data,question=question_for(value),trusted_context=trusted(value))
    assert (plan.period_from,plan.period_to)==(first,last)


@pytest.mark.parametrize('metric,geo,first,last,status',[
    ('rail.freight_tonnes','AT','2010','2023','completed'),('rail.passenger_km','HU','2004','2025','partial')])
def test_full_range_turn_retains_every_period_and_reports_gaps(db,ctx,metric,geo,first,last,status):
    import asyncio
    from uuid import uuid4
    from railway_engine.api.stream.store import Store
    from tests.engine.RL.test_planner_runtime import run_request,text_request,plan_calls
    value=full_ask(metric=metric,geo=geo)
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Full range proof'))
    events,_,_,record=asyncio.run(run_request(db,stream,text_request(boot,question_for(value)),plan_calls(value)))
    assert events[-1]['data']['status']==status,(record['compile_attempts'],repr(events))
    widget=next(e['data'] for e in events if e['type']=='data-widget')
    assert len(widget['render_tables']['main'])==int(last)-int(first)+1
    assert (record['pipeline']['period_from'],record['pipeline']['period_to'])==(first,last)
    if status=='partial':
        assert any(m['reason']=='suppressed' for m in record['pipeline']['coverage']['missing'])
