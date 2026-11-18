"""Checked database outputs feed the same measure to claims and widgets."""
import asyncio
from uuid import uuid4

import pytest

from railway_engine.api.stream.store import Store
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import read_complete
from tests.engine.RL.test_planner_runtime import run_request, text_request, plan_calls
from tests.engine.SS.fixtures import ask_value, question_for


@pytest.mark.parametrize('step,expected',[
    ({'op':'cagr','from':'2010','to':'2014','basis':'year','by':'geo'},'compound annual growth rate'),
    ({'op':'window','fn':'mean','size':3,'missing':'complete'},'trailing 3-year mean'),
    ({'op':'geo_difference','left':{'source':None,'geo':'AT'},'right':{'source':None,'geo':'HU'}},'difference between'),
    ({'op':'ratio','left':{'source':None,'geo':'AT'},'right':{'source':None,'geo':'HU'}},'ratio of'),
])
def test_checked_calculation_measure_survives_storage_and_widget_reopen(db,ctx,step,expected):
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Measure identity'))
    value=ask_value(geos=('AT','HU') if 'left' in step else ('AT',));value.update(steps=[step],outputs=[{'show':'step','step':0}])
    events,live,ports,_=asyncio.run(run_request(db,stream,text_request(boot,question_for(value)),plan_calls(value)))
    assert events[-1]['data']['status'] in ('completed','partial'),events
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert all(expected in c['text'] for c in answer['claims'])
    summary=''.join(s.get('text','') for row in answer['summary']['sentences'] for s in row['segments'])
    assert expected in summary
    for widget in (e['data'] for e in events if e['type']=='data-widget'):
        full=asyncio.run(ports.widget(live,widget['widget_id'],None))
        raw=read_complete(ServingStore(db),live,full['spec']['sources'][0]['handle'])
        assert raw['render_tables']['calculation']['parameters']==step
        assert full['execution']['table']==raw['data']
        annotations=full['presentation']['render_tables']['annotations']
        summaries=[a for a in annotations if a['values'].get('_vw_first_period')]
        assert summaries
        assert all(expected in a['values']['_vw_text'] and a['evidence_ids'] for a in summaries)
        assert all(set(a['evidence_ids']) <= {e for r in raw['data'] for e in r['evidence_ids']} for a in summaries)
