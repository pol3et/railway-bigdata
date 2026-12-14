"""Persisted report/source boundary with the actual runtime reader roles."""
import asyncio
import time
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

from railway_engine.api.stream.http import terminal
from railway_engine.api.stream.store import Store
from railway_engine.api.stream.widget_actions import stream_widget
from railway_engine.runtime.loop.ports import Ports
from railway_engine.runtime.loop.service import Loop
from railway_engine.tools.evidence.service import EvidenceTools
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions
from tests.engine.RL.test_explain import INCIDENT, pin
from tests.engine.RL.support import LocalPorts


class NoModel:
    def complete(self, role, messages, tools, *args, **kwargs):
        # Scope understanding is scripted; all evidence and calculations remain real.
        assert kwargs.get('tool_choice') == 'stats_query'
        assert [t['name'] for t in tools] == ['stats_query']
        from tests.engine.BE.live_fixture import query_args
        plan = query_args(['AT']) | dict(metric_id='rail.freight_tonnes',
            binding_id='eurostat.rail_go_total.ths_t',period_from='2008',period_to='2009')
        return dict(cost={'settled':0},tool_call=dict(name='stats_query',arguments=plan,call_id='fixture-scope'))


def request(boot, text=INCIDENT, selection=None):
    return boot | dict(client_request_id=str(uuid4()), message=dict(id=str(uuid4()), text=text),
                       selection=selection or [], answer_to=None)


async def save_report(db, stream):
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='Untrusted title: Hungary passenger counts'))
    ctx = stream.admit(request(boot, 'Freight in Austria over years'))['context']
    ports = Ports(db, db, db, NoModel(), evidence_url='', workspace_url='', cancel=asyncio.Event(), deadline=time.monotonic()+45)
    ctx = await ports.record(ctx, 1, 'snapshot', {})
    await ports.freeze(ctx)
    ctx = await ports.record(ctx, 2, 'stats_query', {})
    args = dict(metric_id='rail.freight_tonnes', binding_id=None, geo=['AT'], frequency='A',
        period_from='2010', period_to='2014', rollup_to=None, dim1=None, values1=[], dim2=None, values2=[],
        group_by=[], other_publishers='none', as_of=None)
    result = EvidenceTools(db, manifest_handle=ports.manifest_handle, expires_at=ports.expires_at).call('stats_query', args, ctx)
    assert result['ok'], result
    ctx = await ports.record(ctx, 3, 'render_widget', {})
    tools = WorkspaceTools(WidgetVersions(db), manifest_handle=ports.manifest_handle, expires_at=ports.expires_at)
    result = tools.call('render_widget', dict(handle=result['handle'], preset='line', title=None), ctx)
    assert result['ok'], result
    full = tools.read(ctx, result['data']['widget_id'])
    event = dict(seq=1, part_id='w:fixture', type='data-widget', data=stream_widget(full))
    stream.append(ctx, event)
    stream.finish(ctx, terminal(ctx['agent_run_id'], 'completed', 'fixture'))
    return boot, full


@pytest.mark.parametrize('selected', [False, True])
def test_saved_report_missing_predecessor_addition_requires_acceptance(db, ctx, selected):
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot, full = asyncio.run(save_report(db, stream))
    selection = pin(full, render_hash=full['presentation']['render_hash'])
    req = request(boot, selection=[selection] if selected else [])
    live = stream.admit(req)['context']
    before = db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0]
    saved_widgets = stream.snapshot(boot['report_id'])['widgets']
    roles = {f'e0_api_{uuid4().hex}': ('rail_agent_writer', 'rail_result_reader', 'app_rw'),
             f'e0_workspace_{uuid4().hex}': ('rail_widget_writer', 'rail_result_reader', 'rail_step_runner')}
    for role, members in roles.items():
        db.execute(sql.SQL('CREATE ROLE {} NOLOGIN INHERIT').format(sql.Identifier(role)))
        db.execute(sql.SQL('GRANT {} TO {} WITH INHERIT TRUE').format(
            sql.SQL(',').join(map(sql.Identifier, members)), sql.Identifier(role)))
    async def execute():
        with psycopg.connect(db.info.dsn, autocommit=True) as api, psycopg.connect(db.info.dsn, autocommit=True) as workspace:
            for connection, role in zip((api, workspace), roles):
                connection.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(role)))
            ports = LocalPorts(api, db, workspace, NoModel(), evidence_url='', workspace_url='', cancel=asyncio.Event(), deadline=time.monotonic()+45)
            from .routing_support import routed_ports
            routed_ports(ports,'explain-change')
            return [e async for e in Loop(ports).run(live['workspace_id'], live['conversation_id'], req,
                context=live, cancel=ports.cancel, deadline=ports.deadline)]
    try:
        events = asyncio.run(execute())
    finally:
        for role in roles:
            db.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(role)))
    if selected:
        assert events[-1]['data']['finish_reason'] == 'answered', events
        assert 'No earlier period was substituted' in str(events)
        assert 'AT' in str(events) and 'rail.freight_tonnes' in str(events)
    else:
        from .test_planner_runtime import accept_saved_addition
        added = accept_saved_addition(db, stream, boot, saved_widgets, events, live)
        assert {row['values']['geo'] for row in added['render_tables']['main']} == {'AT'}
    assert db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0] == before + int(not selected)
    assert not any(e['type'] == 'data-widget' for e in events)
    assert db.execute('SELECT count(*) FROM ops.model_call WHERE agent_run_id=%s', (live['agent_run_id'],)).fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM conv.tool_call WHERE agent_run_id=%s', (live['agent_run_id'],)).fetchone()[0] == 3 + int(not selected)


def test_real_report_scope_rejects_another_report(db, ctx):
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot, full = asyncio.run(save_report(db, stream))
    other = stream.bootstrap(dict(client_request_id=str(uuid4()), title='Another report'))
    req = request(other, selection=[pin(full, render_hash=full['presentation']['render_hash'])])
    # Admission also has its own selection scope checks. Exercise the loop's
    # independent check with a genuinely admitted current-conversation context.
    live = stream.admit(request(other))['context']
    async def execute():
        ports = Ports(db, db, db, NoModel(), evidence_url='', workspace_url='', cancel=asyncio.Event(), deadline=time.monotonic()+45)
        from .routing_support import routed_ports
        routed_ports(ports,'explain-change')
        return [e async for e in Loop(ports).run(live['workspace_id'], live['conversation_id'], req,
            context=live, cancel=ports.cancel, deadline=ports.deadline)]
    events = asyncio.run(execute())
    assert events[-1]['data']['finish_reason'] == 'SCOPE_MISMATCH', events
