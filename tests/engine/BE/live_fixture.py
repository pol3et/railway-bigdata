"""Manifest-backed publisher fixtures for live selected-widget tests."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from railway_engine.db.serving import ServingStore
from railway_engine.tools.evidence.snapshot import freeze
from railway_engine.tools.evidence.service import EvidenceTools
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions
from tests.engine.TF.fixtures import context, next_call


def expiry():
    return (datetime.now(UTC) + timedelta(seconds=40)).isoformat()


def query_args(geos):
    return dict(metric_id='rail.passenger_km', binding_id=None, geo=geos, frequency='A',
        period_from='2010', period_to='2014', rollup_to=None, dim1=None, values1=[],
        dim2=None, values2=[], group_by=[], other_publishers='none', as_of=None)


def saved_widget(db, *, metric_id='rail.passenger_km'):
    c = context(db)
    handle = freeze(db, c, expires_at=expiry())
    c = next_call(db, c, 'stats_query', 2)
    result = EvidenceTools(db, manifest_handle=handle, expires_at=expiry()).call('stats_query', query_args(['HU', 'AT']) | dict(metric_id=metric_id), c)
    assert result['ok'], result
    c = next_call(db, c, 'render_widget', 3)
    widget = WorkspaceTools(WidgetVersions(db), expires_at=expiry(), manifest_handle=handle).call(
        'render_widget', dict(handle=result['handle'], preset='line', title=None), c)
    assert widget['ok'], widget
    full = WorkspaceTools(WidgetVersions(db)).read(c, widget['data']['widget_id'], 1)
    ServingStore(db).finish_run(c, c['agent_run_id'], dict(status='completed'))
    selected = dict(kind='widget', widget_id=widget['data']['widget_id'], version=1,
        render_hash=full['presentation']['render_hash'], row_ids=[], keys={}, column=None,
        range=None, passage_id=None, char_span=None)
    return c, selected


def request(c, text, *, selection=None, answer_to=None):
    return dict(conversation_id=c['conversation_id'], report_id=None, client_request_id=str(uuid4()),
        message=dict(id=str(uuid4()), text=text), selection=selection or [], answer_to=answer_to)


def publish_catalogue(db, root):
    import importlib.util
    from pathlib import Path
    from railway_engine.catalogue.reference import accept_reference
    path = Path(__file__).resolve().parents[3] / 'db/tests/K/helpers.py'
    spec = importlib.util.spec_from_file_location('be_live_catalogue', path)
    helpers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helpers)
    helpers.publish_sources(db, root)
    accept_reference(db, **helpers.actor(db))
