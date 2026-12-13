"""A claimed edit resumes with its own frozen manifest after process loss."""
import asyncio
from copy import deepcopy
import time
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from railway_engine.api.stream.store import Store
from railway_engine.calculations import CalculationError
from railway_engine.db.serving import ServingStore
from railway_engine.runtime.loop.ports import Ports
from railway_engine.runtime.loop.service import Loop
from railway_engine.tools.evidence.service import EvidenceTools
from railway_engine.tools.evidence.snapshot import load, merge_identities
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.widgets.versions.storage import read_complete
from tests.engine.TE.conftest import db
from tests.engine.BE.live_fixture import saved_widget, request, query_args


FINAL = dict(status='completed', reason=None, answer_type='widget_change', claims=[], verdicts=[],
    coverage=[], widget_refs=[], limitations=[], question=None, next_actions=[])


class Script:
    """Only the model reply boundary is synthetic; storage/tools/loop are real."""
    def __init__(self, widget_id=None):
        self.widget_id, self.calls, self.handle = widget_id, 0, None
    def complete(self, *args, **kwargs):
        self.calls += 1
        if self.widget_id and self.calls == 1:
            name, arguments = 'stats_query', query_args(['EU27_2020'])
        elif self.widget_id and self.calls == 2:
            name, arguments = 'step_append', dict(widget_id=self.widget_id, position='auto', show=True, handle=self.handle)
        else:
            name, arguments = 'final_answer', FINAL
        return dict(cost={'settled': 0}, tool_call=dict(call_id=str(self.calls), name=name, arguments=arguments))


def ports_for(db, model):
    signal = asyncio.Event()
    ports = Ports(db, db, db, model, evidence_url='', workspace_url='', cancel=signal, deadline=time.monotonic()+40)
    async def direct(name, arguments, ctx):
        service = (WorkspaceTools(WidgetVersions(db), expires_at=ports.expires_at, manifest_handle=ports.manifest_handle)
            if name == 'step_append' else EvidenceTools(db, expires_at=ports.expires_at, manifest_handle=ports.manifest_handle))
        result = service.call(name, arguments, ctx)
        if name == 'stats_query' and result['ok']:
            model.handle = result['handle']
        return result, {}
    ports.tool = direct
    return ports


def run_edit(db, store, ctx, message, model, *, finalize=True):
    async def run():
        ports = ports_for(db, model)
        if message['selection'] and not message['answer_to']:
            from tests.engine.RL.planner_support import SelectedModel
            ports.gateway=SelectedModel(model,db,ctx)
        events = [event async for event in Loop(ports).run(ctx['workspace_id'], ctx['conversation_id'], message,
            context=ctx, cancel=ports.cancel, deadline=ports.deadline)]
        for event in events[:-1]:
            store.append(ctx, event)
        if finalize:
            store.finish(ctx, events[-1])
        return ports, events
    return asyncio.run(run())


def pending_choice(db, *, crash=False):
    seed, selected = saved_widget(db)
    url = db.info.dsn
    store = Store(url, url, seed['workspace_id'], seed['user_id'])
    message = request(seed, 'Add the EU average', selection=[selected])
    origin = store.admit(message)['context']
    ports, events = run_edit(db, store, origin, message, Script(), finalize=not crash)
    assert events[-1]['data']['status'] == 'needs_input', events
    question = next(e['data']['question_id'] for e in events if e['type'] == 'data-question')
    return store, origin, question, selected, ports.manifest_handle


def test_resume_after_simulated_crash_registers_current_run_and_completes(db, tmp_path):
    from tests.engine.TF.fixtures import publish_document, FixedEmbedder
    from railway_engine.documents.search.service import SearchService
    document = publish_document(db, tmp_path / "late-enrichment")
    store, origin, question, selected, old_handle = pending_choice(db, crash=True)
    original = load(db, origin, old_handle)
    assert original['representations']['chunks'] == []
    with db.transaction():
        SearchService(db, embedder=FixedEmbedder()).index_reading(document['reading_id'], dict(
            embedding_model=FixedEmbedder.model, model_revision=FixedEmbedder.revision, keyword_engine='builtin'))
    assert db.execute('SELECT count(*) FROM doc.chunk').fetchone()[0] > 0
    url = db.info.dsn
    # Lose all process-local ports/connections after the durable question.
    db.close()
    with psycopg.connect(url, autocommit=True) as reopened:
        restarted = Store(url, url, origin['workspace_id'], origin['user_id'])
        # Recover the interrupted producer after its question was journaled but
        # before its terminal event. The persisted choice survives this crash.
        restarted.finalize(origin['agent_run_id'])
        assert reopened.execute('SELECT status FROM conv.agent_run WHERE id=%s', (origin['agent_run_id'],)).fetchone()[0] == 'failed'
        message = request(origin, 'published_eu', answer_to=question)
        ctx = restarted.admit(message)['context']
        assert ctx['task_id'] == origin['task_id']
        assert ctx['agent_run_id'] != origin['agent_run_id']
        ports, events = run_edit(reopened, restarted, ctx, message, Script(selected['widget_id']))
        assert events[-1]['data']['status'] == 'awaiting_approval', events
        assert WidgetVersions(reopened).read(ctx,selected['widget_id'])['spec']['version']==1
        from tests.engine.ES.fixtures import accept_proposal
        accept_proposal(reopened,dict(ctx=ctx,events=events))
        assert ports.manifest_handle != old_handle
        frozen = load(reopened, ctx, ports.manifest_handle)
        for key in ('catalogue', 'readings', 'captures', 'decisions', 'representations', 'observations'):
            assert frozen[key] == original[key]
        saved = read_complete(ServingStore(reopened), ctx, ports.manifest_handle)
        assert saved['agent_run_id'] == ctx['agent_run_id']
        assert any(s['result_id'] == read_complete(ServingStore(reopened), ctx, old_handle)['id']
                   for s in frozen['selected_results'])
        widget = WidgetVersions(reopened).read(ctx, selected['widget_id'])
        assert widget['spec']['version'] == 2
        assert {r['values']['geo'] for r in widget['execution']['table']} == {'AT', 'HU', 'EU27_2020'}
        derived = read_complete(ServingStore(reopened), ctx, widget['handle'])
        assert derived['evidence_manifest_sha'] == frozen['evidence_manifest_sha']
        assert derived['render_tables']['manifest_handle'] == ports.manifest_handle
        assert reopened.execute('SELECT count(*) FROM ops.model_call').fetchone()[0] == 1
        assert reopened.execute('SELECT count(*) FROM ops.model_call WHERE agent_run_id=%s',(ctx['agent_run_id'],)).fetchone()[0] == 0


def test_claimed_continuation_still_refuses_the_foreign_run_handle(db):
    store, origin, question, selected, old_handle = pending_choice(db)
    ctx = store.admit(request(origin, 'published_eu', answer_to=question))['context']
    with pytest.raises(CalculationError):
        load(db, ctx, old_handle)
    original = read_complete(ServingStore(db), ctx, old_handle)
    body = deepcopy(original['render_tables']['manifest'])
    merge_identities(body, {'selected_results': [dict(result_id=original['id'],
        manifest_sha=original['evidence_manifest_sha'], widget_ref=None)]})
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_result_writer')
        registered = db.execute('SELECT serve.register_manifest(%s,%s)', (Jsonb(ctx), Jsonb(body))).fetchone()[0]
    ports = ports_for(db, Script())
    asyncio.run(ports.resume(ctx, question))
    first_handle = ports.manifest_handle
    assert ports.manifest['evidence_manifest_sha'] == registered
    asyncio.run(ports.resume(ctx, question))
    assert ports.manifest_handle == first_handle
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest WHERE agent_run_id=%s',
        (ctx['agent_run_id'],)).fetchone()[0] == 1
    assert load(db, ctx, ports.manifest_handle)['version'] == 2
    with pytest.raises(CalculationError):
        load(db, ctx, old_handle)
    with pytest.raises(CalculationError):
        load(db, origin, ports.manifest_handle)


@pytest.mark.parametrize('attack', ['unclaimed_run', 'missing_selection', 'late_enrichment', 'changed_clock'])
def test_continuation_registration_cannot_expand_or_bypass_the_claim(db, tmp_path, attack):
    from railway_engine.documents.search.service import SearchService
    from railway_engine.tools.evidence.snapshot import merge_identities
    from tests.engine.TF.fixtures import publish_document, FixedEmbedder
    document = publish_document(db, tmp_path / 'registered-document')
    store, origin, question, selected, old_handle = pending_choice(db)
    original = read_complete(ServingStore(db), origin, old_handle)
    if attack == 'unclaimed_run':
        ctx = origin | dict(agent_run_id=None, tool_call_id=None, idempotency_key=str(uuid4()))
        serving = ServingStore(db)
        message = serving.append_user_message(ctx, dict(role='user', parts=[], client_request_id=str(uuid4())))
        ctx['agent_run_id'] = serving.start_run(ctx, dict(trigger_message_id=message['id'], client_request_id=str(uuid4()),
            model_profile='synthetic', prompt_profile='evidence', budget_profile='standard',
            prompt_manifest_version='1', runtime_version='BE-test'))['id']
    else:
        ctx = store.admit(request(origin, 'published_eu', answer_to=question))['context']
    body = deepcopy(original['render_tables']['manifest'])
    if attack != 'missing_selection':
        merge_identities(body, {'selected_results': [dict(result_id=original['id'],
            manifest_sha=original['evidence_manifest_sha'], widget_ref=None)]})
    if attack == 'late_enrichment':
        with db.transaction():
            SearchService(db, embedder=FixedEmbedder()).index_reading(document['reading_id'], dict(
                embedding_model=FixedEmbedder.model, model_revision=FixedEmbedder.revision, keyword_engine='builtin'))
        fragment = db.execute('SELECT agent_v.manifest_candidates(%s,%s,%s)',
            ('documents', ctx['source_asof'], ctx['system_asof'])).fetchone()[0]
        assert fragment['representations']['chunks']
        merge_identities(body, fragment)
    if attack == 'changed_clock':
        ctx = ctx | {'system_asof': '2099-01-01T00:00:00Z'}
        body['system_asof'] = ctx['system_asof']
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute('SET LOCAL ROLE rail_result_writer')
        db.execute('SELECT serve.register_manifest(%s,%s)', (Jsonb(ctx), Jsonb(body)))
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest WHERE agent_run_id=%s',
        (ctx['agent_run_id'],)).fetchone()[0] == 0
