"""Synthetic J4 sequence over real report, source, approval and version storage."""
import asyncio
from copy import deepcopy
from uuid import uuid4

from railway_engine.api.stream.store import Store
from railway_engine.runtime.routing.service import selected_chart
from tests.engine.RL.test_planner_runtime import (planned_ask, plan_calls, run_request,
    text_request, accept_saved_addition)
from tests.engine.RL.recorded_cells import publish_recorded_cells
from tests.engine.ES.fixtures import exercise, head, selection, terminal, accept_proposal
from tests.engine.ES.plans import PLANS, op
from tests.engine.BE.live_fixture import query_args
from tests.engine.PA.test_chart_changes import arguments


def saved_bar(db, ctx):
    # Explicit synthetic values, not evidence of the live corpus or model quality.
    publish_recorded_cells(db, dict(id='synthetic-j4', cells=[dict(geo=g,period_key=str(y),
        value=str(n+y-2016), value_status='observed',missing_reason=None,flags=[],cell_flags=[],
        frequency='A',unit_code='MIO_PKM',dataset='rail_pa_total')
        for g,n in (('CZ',100),('DE',200)) for y in range(2016,2021)]))
    stream = Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()),title='Synthetic chart follow-ups'))
    ask = planned_ask()
    ask.update(geos=[{'id':'CZ','from':{'heard':'CZ'}}],steps=[],outputs=[{'show':'series'}],
               period={'from':'2016','to':'2020','origin':{'heard':'2016-2020'}})
    events, live, _, _ = asyncio.run(run_request(db,stream,
        text_request(boot,'rail passenger kilometres CZ 2016-2020'),plan_calls(ask)))
    if events[-1]['data']['status']=='awaiting_approval':
        widget = accept_saved_addition(db,stream,boot,[],events,live)
    else:
        assert events[-1]['data']['status']=='completed',events
        widget = stream.snapshot(boot['report_id'])['widgets'][-1]
    full = head(db,live,widget['widget_id'])
    assert 'bar' in full['interaction']['allowed_presets'], (full['spec']['view'],full['execution']['table'])
    changed = head_to_bar(db,live,full)
    return stream, boot, live, changed, deepcopy(ask)


def head_to_bar(db, live, full):
    from railway_engine.tools.workspace.service import WorkspaceTools
    from railway_engine.widgets.versions import WidgetVersions
    wid = full['spec']['id']
    changed = WorkspaceTools(WidgetVersions(db)).control(
        live | dict(origin='control',agent_run_id=None,tool_call_id=None,task_id=None,turn_id=None,base_version=full['spec']['version'],
                    idempotency_key=str(uuid4())), wid, kind='view',preset='bar',base_period=None)
    assert changed['ok'], changed
    return head(db,live,wid)


def followup(db, live, full, monkeypatch, *, period=False):
    text = 'Show only 2017 and 2018.' if period else 'Add Germany for those same years.'
    values = dict(period_from='2017',period_to='2018') if period else dict(geos=['CZ','DE'])
    kind = 'filter_period' if period else 'series'
    monkeypatch.setitem(PLANS,text,[op(kind,**values)])
    chart = selected_chart(full)
    query = query_args(['CZ','DE']) | dict(period_from=chart['period_from'],period_to=chart['period_to'])
    if period: query.update(values)
    args = arguments(full['spec']['id'],'period' if period else 'series',handle='$append',**values)
    before = deepcopy(full)
    result = exercise(db,live,text,selection(full),[('stats_query',query),('widget_reconfigure',args)])
    assert terminal(result)['status']=='awaiting_approval',result['events']
    assert head(db,live,full['spec']['id'])['spec']==before['spec']
    assert not any(e['type']=='data-widget' for e in result['events'])
    accept_proposal(db,result)
    current = head(db,live,full['spec']['id'])
    assert current['spec']['version']==before['spec']['version']+1
    assert current['spec']['view']['preset']=='bar'
    return current
