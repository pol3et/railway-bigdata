"""Real published cells through compile, execute, durable handles and widgets."""
import asyncio
from datetime import UTC, datetime, timedelta
from copy import deepcopy
import json
import os
from pathlib import Path

import psycopg
import pytest

from railway_engine.ask import runtime
from railway_engine.db.serving import ServingStore
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.widgets.versions.storage import read_complete
from tests.engine.TE.conftest import db, ctx
from .test_statistics_ports import policy_compile, ports, request, QUESTION
from .fixtures import ask, Q1, Q2
from .ports_fixtures import publish_demo_cells, publish_revision


def fresh(ctx, db):
    stamp = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat().replace('+00:00','Z')
    return ctx | dict(source_asof=stamp, system_asof=stamp)


@pytest.mark.parametrize('number', [1, 2])
def test_published_demo_shapes(db, ctx, policy_compile, number):
    policy, _ = policy_compile
    fixture = publish_demo_cells(db, rank=number == 2)
    context = fresh(ctx, db)
    p = ports(db)
    frozen = asyncio.run(p.compile_statistics(context, ask(number), question=Q1 if number == 1 else Q2,
                                             trusted_context={}, skill=policy))
    result = asyncio.run(p.execute_statistics(context, frozen))
    if number == 1:
        assert frozen.pipeline.coverage['expected'] == 12
        assert frozen.pipeline.coverage['observed'] == 11
        changes = {row['values']['geo']:row['values']['percent_change'] for row in result.steps[0]['table']}
        assert changes == {'AT':'5', 'HU':None}
    else:
        assert len(result.steps[1]['table']) == 32
        assert result.steps[1]['table'][0]['values']['value'] == '134'
        assert {row['values']['rank'] for row in result.steps[1]['table']} == {str(n) for n in range(1,33)}
    assert result.citations
    for group in (result.sources, result.steps, result.references):
        for table in group:
            assert read_complete(ServingStore(db), context, table['handle'])['data'] == table['table']


def test_concurrent_revision_does_not_change_snapshot_or_reopened_widget(db, ctx, policy_compile, monkeypatch, tmp_path):
    policy, _ = policy_compile
    # Synthetic clocks deliberately include the concurrent commit, isolating
    # repeatable-read behavior from the separate logical-clock protection.
    future = (datetime.now(UTC)+timedelta(minutes=1)).isoformat().replace('+00:00','Z')
    context = ctx | dict(source_asof=future, system_asof=future)
    p = ports(db)
    before = runtime.compile_ask
    revised = []
    def concurrent(*args, **kwargs):
        plan = before(*args, **kwargs)
        if not revised:
            with psycopg.connect(db.info.dsn, autocommit=True) as writer:
                revised.append(publish_revision(writer))
        return plan
    monkeypatch.setattr(runtime, 'compile_ask', concurrent)
    frozen = asyncio.run(p.compile_statistics(context, request(), question=QUESTION, trusted_context={}, skill=policy))
    assert revised[0] not in p.manifest['readings']
    result = asyncio.run(p.execute_statistics(context, frozen))
    assert all(row['values']['value'] != '777777' for row in result.sources[0]['table'])
    tools = WorkspaceTools(WidgetVersions(db), manifest_handle=frozen.manifest_handle, expires_at=p.expires_at)
    widget_ctx = context | {'idempotency_key':context['agent_run_id']+':widget'}
    created = tools.call('render_widget', dict(handle=result.sources[0]['handle'], preset='line', title=None), widget_ctx)
    assert created['ok'], json.dumps(created)
    widget_id = created['data']['widget_id']
    initial = tools.read(context, widget_id)
    if os.environ.get('RAIL_PORTS_GROWTH') == '1':
        from tests.engine.SS.smoke import add_growth
        add_growth(db, tmp_path)
    reopened = tools.read(context, widget_id)
    assert reopened == initial
    assert read_complete(ServingStore(db), context, result.sources[0]['handle'])['data'] == result.sources[0]['table']
    # A new read at the same logical clocks sees the now-committed revision.
    from psycopg.types.json import Jsonb
    native = frozen.pipeline.sources[0]
    series = next(s for s in frozen.snapshot['series'] if s['dataset_id'] ==
        next(b['dataset_id'] for b in frozen.snapshot['bindings'] if b['id'] == native['binding_version_id'])
        and s['dimensions']['geo'] == 'AT')
    visible = db.execute('SELECT agent_v.ask_cells(%s,%s)', (Jsonb(context), Jsonb([
        dict(binding_version_id=native['binding_version_id'],series_id=series['id'],geo='AT',period='2014')]))).fetchone()[0]
    assert visible['observations'][0]['value_num'] == '777777'
    output = os.environ.get('RAIL_PORTS_SYSTEM_OUTPUT')
    if output:
        out = Path(output)
        out.mkdir(parents=True, exist_ok=True)
        from tests.engine.SS.smoke import query_plans
        evidence = dict(pipelines=frozen.pipeline.to_dict(), handles={
            'sources':[r['handle'] for r in result.sources],'steps':[r['handle'] for r in result.steps]},
            citations=result.citations, reopen={'unchanged':reopened==initial,'widget_id':widget_id},
            pins={'lookup':p._catalogue_turn.lookup_sha256,'snapshot':frozen.pipeline.snapshot_sha256,
                  'rules':frozen.pipeline.rules_sha256,'skill':frozen.pipeline.skill_sha256,
                  'source_asof':context['source_asof'],'system_asof':context['system_asof']},
            counts={'sources':len(result.sources),'steps':len(result.steps),'unrelated_passages':db.execute('SELECT count(*) FROM doc.passage').fetchone()[0]},
            checks={'old_value_frozen':True,'concurrent_revision_visible_to_new_read':True,'reopen_unchanged':True})
        evidence['query-plans'] = query_plans(db,[s['id'] for s in frozen.snapshot['series']],context)
        for name,value in evidence.items():
            (out/(name+'.json')).write_text(json.dumps(value,indent=2,default=str)+'\n')
