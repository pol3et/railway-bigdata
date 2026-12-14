"""New native handles retain the existing source, why and edit boundaries."""
import asyncio
from uuid import uuid4

from railway_engine.api.stream.http import terminal
from railway_engine.api.stream.store import Store
from railway_engine.api.stream.widget_actions import stream_widget
from railway_engine.db.serving import ServingStore
from railway_engine.runtime.loop.explanation_checks import exact_change
from railway_engine.skills.explain_change.legacy import saved_subjects
from railway_engine.runtime.loop.sources import selected_sources
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.widgets.versions.storage import read_complete
from tests.engine.TE.conftest import db, ctx
from tests.engine.RL.test_explain import pin
from tests.engine.RL.test_explain_saved import request as chat_request
from tests.engine.TW.fixtures import rescale
from .test_statistics_ports import policy_compile, ports, request, QUESTION


def test_new_handle_supports_source_why_and_pending_edit(db, ctx, policy_compile):
    policy, _ = policy_compile
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='Synthetic ports compatibility'))
    current = stream.admit(chat_request(boot, QUESTION))['context']
    p = ports(db)
    current = asyncio.run(p.record(current, 1, 'snapshot', {}))
    frozen = asyncio.run(p.compile_statistics(current, request(), question=QUESTION, trusted_context={}, skill=policy))
    result = asyncio.run(p.execute_statistics(current, frozen))
    current = asyncio.run(p.record(current, 2, 'render_widget', {}))
    tools = WorkspaceTools(WidgetVersions(db), manifest_handle=frozen.manifest_handle, expires_at=p.expires_at)
    created = tools.call('render_widget', dict(handle=result.sources[0]['handle'], preset='line', title=None), current)
    assert created['ok'], created
    full = tools.read(current, created['data']['widget_id'])
    stream.append(current, dict(seq=1, part_id='w:ports', type='data-widget', data=stream_widget(full)))
    stream.finish(current, terminal(current['agent_run_id'], 'completed', 'fixture'))
    selection = pin(full, render_hash=full['presentation']['render_hash'])
    req = chat_request(boot, 'Why did this change?', selection=[selection])
    follow = stream.admit(req)['context']
    next_ports = ports(db)
    subjects = asyncio.run(saved_subjects(next_ports, req, follow))
    assert len(subjects) == 1 and subjects[0].geo == 'AT'
    native = read_complete(ServingStore(db), follow, result.sources[0]['handle'])
    assert len(exact_change(native, subjects[0], '2010', '2014')) == 2
    captures, lines, _ = asyncio.run(selected_sources(next_ports, req, follow))
    assert captures and lines
    edited_context = asyncio.run(next_ports.record(follow, 2, 'step_rescale', {})) | {'base_version':1}
    edits = WorkspaceTools(WidgetVersions(db), manifest_handle=next_ports.manifest_handle, expires_at=next_ports.expires_at)
    edited = edits.call('step_rescale', rescale(full['spec']['id'], base_period='2010'), edited_context)
    assert not edited['ok'] and edited['code'] == 'APPROVAL_REQUIRED', edited
    proposals = db.execute('''SELECT id::text,status,request->>'tool',widget_id::text,
        preview->>'base_version',decided_at,applied_at FROM serve.approval
        WHERE workspace_id=%s AND conversation_id=%s''',
        (follow['workspace_id'],follow['conversation_id'])).fetchall()
    assert proposals == [(edited['item_id'],'pending','step_rescale',full['spec']['id'],'1',None,None)]
    unchanged = edits.read(follow, full['spec']['id'])
    assert unchanged['spec'] == full['spec']
    assert unchanged['presentation']['render_hash'] == full['presentation']['render_hash']
    # A pending proposal has not made the selected saved version stale.
    retained = asyncio.run(saved_subjects(next_ports, req, follow))
    assert len(retained) == 1 and retained[0].geo == 'AT'
