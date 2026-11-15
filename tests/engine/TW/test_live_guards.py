from datetime import UTC, datetime, timedelta
from copy import deepcopy

import pytest


def test_live_render_derives_title_and_rejects_poison_before_commit(h):
    from railway_engine.tools.workspace.service import WorkspaceTools
    from railway_engine.widgets.versions import WidgetVersions
    expires=(datetime.now(UTC)+timedelta(seconds=30)).isoformat()
    versions=WidgetVersions(h.conn)
    server=WorkspaceTools(versions, expires_at=expires)
    counts=h.counts()
    result=server.call("render_widget", {"handle":h.left,"preset":"line","title":"Fabricated 999"},h.ctx(None))
    assert not result["ok"]
    assert h.counts() == counts


def test_live_render_rejects_terminal_run(h):
    from railway_engine.tools.workspace.service import WorkspaceTools
    from railway_engine.widgets.versions import WidgetVersions
    from railway_engine.db.serving import ServingStore
    import psycopg
    ctx=h.ctx(None)
    counts=h.counts()
    ServingStore(h.conn).finish_run(ctx,h.run,{"status":"cancelled"})
    server=WorkspaceTools(WidgetVersions(h.conn), expires_at=(datetime.now(UTC)+timedelta(seconds=30)).isoformat())
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), h.conn.transaction():
        server.call("render_widget",{"handle":h.left,"preset":"line","title":None},ctx)
    assert h.counts() == counts
