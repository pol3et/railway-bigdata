"""Recorded J7 control shapes, with explicit synthetic cells and real consent."""
from copy import deepcopy

import pytest

from railway_engine.db.serving import ServingStore
from railway_engine.runtime.routing.edit_request import resolve_edit_request
from railway_engine.runtime.loop.edit_scope import bind_edit_scope
from railway_engine.widgets.versions.storage import read_complete
from tests.engine.TE.conftest import db, ctx
from tests.engine.W.chart_followup_support import saved_bar
from tests.engine.ES.fixtures import exercise, head, selection, terminal, accept_proposal
from tests.engine.ES.plans import PLANS, op
from tests.engine.PA.test_chart_changes import arguments
from tests.engine.BE.live_fixture import query_args


@pytest.mark.parametrize('order', [(0,1,2), (2,1,0), (1,2,0)])
def test_long_cz_3_combines_countries_period_and_view_in_one_consent(db, ctx, monkeypatch, order):
    _, _, live, before, _ = saved_bar(db, ctx)
    text = 'Return to Czechia for 2016 through 2018; make a line chart.'
    controls = [op('series', geos=['CZ']), op('filter_period', period_from='2016', period_to='2018'),
        op('view', preset='line')]
    monkeypatch.setitem(PLANS, text, [controls[i] for i in order])
    query = query_args(['CZ']) | dict(period_from='2016', period_to='2018')
    change = arguments(before['spec']['id'], 'series', geos=['CZ'],
        period_from='2016', period_to='2018', preset='line', handle='$append')
    result = exercise(db, live, text, selection(before),
        [('stats_query', query), ('widget_reconfigure', change)])
    assert terminal(result)['status'] == 'awaiting_approval', result['events']
    assert head(db, live, before['spec']['id'])['spec'] == before['spec']
    count = db.execute("SELECT count(*) FROM serve.approval WHERE request->'context'->>'agent_run_id'=%s",
        (result['ctx']['agent_run_id'],)).fetchone()[0]
    assert count == 1
    accept_proposal(db, result)
    after = head(db, live, before['spec']['id'])
    assert after['spec']['version'] == before['spec']['version'] + 1
    assert after['spec']['view']['preset'] == 'line'
    assert {(r['values']['geo'], r['values']['period']):r['values']['value']
        for r in after['execution']['table']} == {('CZ','2016'):'100', ('CZ','2017'):'101', ('CZ','2018'):'102'}
    assert all(c['citations'] for c in after['presentation']['cells'])


@pytest.mark.parametrize('preset', ['line', 'bar', 'table'])
def test_long_cz_4_pipeline_view_keeps_all_source_cells_after_approval(db, ctx, monkeypatch, preset):
    _, _, live, before, _ = saved_bar(db, ctx)
    text = 'Keep that chart as a '+preset+' instead.'
    monkeypatch.setitem(PLANS, text, [op('view', preset=preset)])
    source = read_complete(ServingStore(db), live, before['spec']['sources'][0]['handle'])
    assert source['render_tables']['pipeline_sha256']
    result = exercise(db, live, text, selection(before),
        [('widget_reconfigure', arguments(before['spec']['id'], preset=preset))])
    assert terminal(result)['status'] == 'awaiting_approval', result['events']
    accept_proposal(db, result)
    after = head(db, live, before['spec']['id'])
    assert after['spec']['view']['preset'] == preset
    assert after['execution']['table'] == before['execution']['table']
    assert after['spec']['sources'] == before['spec']['sources']


def test_pipeline_analysis_allows_view_without_enabling_arithmetic(db, ctx):
    from railway_engine.statistics.types import ScopeError
    _, _, live, before, _ = saved_bar(db, ctx)
    source = deepcopy(read_complete(ServingStore(db), live, before['spec']['sources'][0]['handle']))
    source['kind'] = 'analysis'
    slots = resolve_edit_request(dict(operations=[op('view', preset='table')]), selection=selection(before))
    scope = bind_edit_scope(slots, widget=before, source=source, manifest_handle='checked')
    assert scope.operations[0].preset == 'table'
    arithmetic = resolve_edit_request(dict(operations=[op('index', base_period='2016')]), selection=selection(before))
    with pytest.raises(ScopeError, match='arithmetic'):
        bind_edit_scope(arithmetic, widget=before, source=source, manifest_handle='checked')


@pytest.mark.parametrize('start,end,first,last', [
    ('2017', None, '2017', '2020'),
    (None, '2018', '2016', '2018'),
])
def test_combined_series_and_one_sided_period(db, ctx, monkeypatch, start, end, first, last):
    _, _, live, before, _ = saved_bar(db, ctx)
    text = 'Change countries and one period endpoint'
    monkeypatch.setitem(PLANS, text, [op('series', geos=['CZ']),
        op('filter_period', period_from=start, period_to=end)])
    query = query_args(['CZ']) | dict(period_from=first, period_to=last)
    change = arguments(before['spec']['id'], 'series', geos=['CZ'],
        period_from=start, period_to=end, handle='$append')
    result = exercise(db, live, text, selection(before),
        [('stats_query', query), ('widget_reconfigure', change)])
    assert terminal(result)['status'] == 'awaiting_approval', result['events']
    accept_proposal(db, result)
    after = head(db, live, before['spec']['id'])
    assert {r['values']['period'] for r in after['execution']['table']} == {
        str(year) for year in range(int(first), int(last) + 1)}
    assert {r['values']['geo'] for r in after['execution']['table']} == {'CZ'}
