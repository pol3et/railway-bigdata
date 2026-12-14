from datetime import UTC, datetime, timedelta
from threading import Event

import psycopg
from psycopg.pq import TransactionStatus
import pytest

from railway_engine.calculations import CalculationError
from railway_engine.db.serving import ServingStore
from railway_engine.tools.evidence import snapshot
from railway_engine.tools.evidence.service import EvidenceTools
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.widgets.versions.storage import read_complete
from tests.engine.TF.fixtures import context, next_call


def expiry():
    return (datetime.now(UTC) + timedelta(seconds=40)).isoformat()


def test_U12_empty_snapshot_is_explicit():
    from infra.containers.test_support import migrated_test_database
    with migrated_test_database(None, "postgresql://postgres@127.0.0.1:55430/postgres") as url:
        with psycopg.connect(url, autocommit=True) as db:
            c = context(db)
            result = snapshot.load(db, c, snapshot.freeze(db, c, expires_at=expiry()))
            assert result["observations"] == []
            assert result["captures"] == []
            assert result["selected_results"] == []
            assert result["version"] == 2


def query_widget(db, ctx):
    h = snapshot.freeze(db, ctx, expires_at=expiry())
    ctx = next_call(db, ctx, "stats_query", 2)
    args = dict(metric_id="rail.passenger_km", binding_id=None, geo=["HU", "AT"], frequency="A",
        period_from="2010", period_to="2014", rollup_to=None, dim1=None, values1=[], dim2=None,
        values2=[], group_by=[], other_publishers="none", as_of=None)
    result = EvidenceTools(db, manifest_handle=h, expires_at=expiry()).call("stats_query", args, ctx)
    assert result["ok"], result
    ctx = next_call(db, ctx, "render_widget", 3)
    versions = WidgetVersions(db)
    widget = WorkspaceTools(versions, expires_at=expiry(), manifest_handle=h).call("render_widget",
        dict(handle=result["handle"], preset="line", title=None), ctx)
    assert widget["ok"], widget
    return h, result, versions.read(ctx, widget["data"]["widget_id"], 1)


def test_U10_conversation_handle_refused_before_widget_write(db, ctx):
    _, result, _ = query_widget(db, ctx)
    other = context(db, ctx["conversation_id"])
    h = snapshot.freeze(db, other, expires_at=expiry())
    other = next_call(db, other, "render_widget", 2)
    before = db.execute("SELECT count(*) FROM serve.widget_version").fetchone()[0]
    reply = WorkspaceTools(WidgetVersions(db), expires_at=expiry(), manifest_handle=h).call("render_widget",
        dict(handle=result["handle"], preset="line", title=None), other)
    assert not reply["ok"] and reply["code"] == "SCOPE_MISMATCH"
    assert db.execute("SELECT count(*) FROM serve.widget_version").fetchone()[0] == before


@pytest.mark.parametrize("limit", ["MAX_ROWS", "MAX_IDENTITIES", "MAX_METADATA_BYTES"])
def test_U12_overflow_is_atomic(db, ctx, monkeypatch, limit):
    before = db.execute("SELECT count(*) FROM serve.derived_result").fetchone()[0]
    monkeypatch.setattr(snapshot, limit, 0)
    with pytest.raises(CalculationError) as error:
        snapshot.freeze(db, ctx, expires_at=expiry())
    assert error.value.code == "ROW_LIMIT_EXCEEDED"
    assert db.execute("SELECT count(*) FROM serve.derived_result").fetchone()[0] == before
    assert db.execute("SELECT count(*) FROM serve.evidence_manifest").fetchone()[0] == 0
    assert db.info.transaction_status == TransactionStatus.IDLE


def test_U13_cancel_after_save_rolls_back_manifest_and_result(db, ctx, monkeypatch):
    cancel = Event()
    original = ServingStore.save_result
    def save(self, *args):
        result = original(self, *args)
        cancel.set()
        return result
    monkeypatch.setattr(ServingStore, "save_result", save)
    with pytest.raises(TimeoutError):
        snapshot.freeze(db, ctx, expires_at=expiry(), cancel=cancel)
    assert db.execute("SELECT count(*) FROM serve.evidence_manifest").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM serve.derived_result").fetchone()[0] == 0
    assert db.info.transaction_status == TransactionStatus.IDLE


def test_U13_expiry_after_save_rolls_back(db, ctx, monkeypatch):
    original = ServingStore.save_result
    def save(self, *args):
        original(self, *args)
        snapshot.guard(self.connection, ctx, "2000-01-01T00:00:00Z")
    monkeypatch.setattr(ServingStore, "save_result", save)
    with pytest.raises((psycopg.errors.QueryCanceled, psycopg.errors.ObjectNotInPrerequisiteState)):
        snapshot.freeze(db, ctx, expires_at=expiry())
    assert db.execute("SELECT count(*) FROM serve.evidence_manifest").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM serve.derived_result").fetchone()[0] == 0
    assert db.info.transaction_status == TransactionStatus.IDLE


def test_U11_U28_selected_version_and_direct_controls_keep_source_manifest(db, ctx):
    h, result, widget = query_widget(db, ctx)
    rendered = WorkspaceTools(WidgetVersions(db)).read(ctx, widget["spec"]["id"], 1)
    selected = dict(widget_id=widget["spec"]["id"], version=1, render_hash=rendered["presentation"]["render_hash"])
    other = context(db, ctx["conversation_id"])
    chosen = snapshot.load(db, other, snapshot.freeze(db, other, expires_at=expiry(), widget_ref=selected))
    assert any(s.get("widget_ref") == selected for s in chosen["selected_results"])
    assert chosen["widget_ref"] == selected
    assert chosen["widget_sources"] == widget["spec"]["sources"]
    assert "widget_ref" not in chosen["identity_manifest"]
    before = read_complete(ServingStore(db), ctx, widget["handle"])
    direct = ctx | dict(origin="control", task_id=None, turn_id=None, tool_call_id=None, agent_run_id=None,
                        base_version=1, idempotency_key="direct-control-TF",
                        source_asof="2099-01-01T00:00:00Z", system_asof="2099-01-01T00:00:00Z")
    advanced = WidgetVersions(db).control(direct, selected["widget_id"], kind="view", preset="bar", base_period=None)
    assert advanced["ok"], advanced
    after = read_complete(ServingStore(db), direct, advanced["handle"])
    assert after["evidence_manifest_sha"] == before["evidence_manifest_sha"]
    assert after["refreshed_from_id"] == before["id"]
    assert after["source_asof"] == before["source_asof"]
    assert after["system_asof"] == before["system_asof"]
    assert snapshot.load(db, other, chosen["manifest_handle"]) == chosen
    assert WidgetVersions(db).read(direct, selected["widget_id"], 1)["execution"] == widget["execution"]
    stale = WidgetVersions(db).control(direct | {"idempotency_key": "stale-TF"}, selected["widget_id"],
                                      kind="view", preset="table", base_period=None)
    assert not stale["ok"] and stale["code"] == "STALE_VERSION"
    undo_context = direct | dict(origin="undo", base_version=2, idempotency_key="undo-TF")
    undone = WidgetVersions(db).undo(undo_context, selected["widget_id"], scope="call")
    assert undone["ok"], undone
    restored = read_complete(ServingStore(db), undo_context, undone["handle"])
    assert restored["evidence_manifest_sha"] == before["evidence_manifest_sha"]
    assert restored["refreshed_from_id"] == after["id"]
    assert restored["source_asof"] == before["source_asof"]
    assert restored["system_asof"] == before["system_asof"]
    assert undone["execution"]["table"] == widget["execution"]["table"]


def test_selected_current_task_pending_edit_keeps_closed_manifest_and_provenance(db, ctx):
    _, _, widget = query_widget(db, ctx)
    shown = WorkspaceTools(WidgetVersions(db)).read(ctx, widget['spec']['id'], 1)
    selected = dict(widget_id=widget['spec']['id'], version=1, render_hash=shown['presentation']['render_hash'])
    edit_ctx = context(db, ctx['conversation_id'])
    handle = snapshot.freeze(db, edit_ctx, expires_at=expiry(), widget_ref=selected)
    manifest = snapshot.load(db, edit_ctx, handle)
    edit_ctx = next_call(db, edit_ctx, 'step_rescale', 2) | dict(base_version=1)
    reply = WorkspaceTools(WidgetVersions(db), expires_at=expiry(), manifest_handle=handle).call('step_rescale',
        dict(widget_id=selected['widget_id'], position='auto', show=True, field=None, method='index_base',
             base_period='2010', base_item=None, per=None, scale=None), edit_ctx)
    assert not reply['ok'] and reply['code'] == 'APPROVAL_REQUIRED', reply
    proposals = db.execute('''SELECT id::text,status,request->>'tool',widget_id::text,
        preview,decided_at,applied_at FROM serve.approval
        WHERE workspace_id=%s AND conversation_id=%s''',
        (edit_ctx['workspace_id'],edit_ctx['conversation_id'])).fetchall()
    assert len(proposals) == 1
    proposal, status, tool, target, preview, decided, applied = proposals[0]
    assert (proposal,status,tool,target,decided,applied) == (
        reply['item_id'],'pending','step_rescale',selected['widget_id'],None,None)
    assert preview['base_version'] == selected['version']
    assert preview['manifest_handle'] == handle
    assert preview['row_count'] == len(preview['rows']) == 10
    unchanged = WorkspaceTools(WidgetVersions(db)).read(edit_ctx, selected['widget_id'])
    assert unchanged['spec'] == widget['spec']
    assert unchanged['presentation']['render_hash'] == selected['render_hash']
    assert unchanged['execution']['row_lineage'] == widget['execution']['row_lineage']
    frozen = snapshot.load(db, edit_ctx, handle)
    assert frozen['widget_ref'] == selected
    assert frozen['evidence_manifest_sha'] == manifest['evidence_manifest_sha']
