from tests.engine.PA.helpers import approved_call
from datetime import UTC, datetime, timedelta
from copy import deepcopy
from uuid import uuid4

import pytest


def live_source(db, ctx):
    from railway_engine.tools.evidence.snapshot import freeze
    from railway_engine.tools.evidence.service import EvidenceTools
    from tests.engine.TF.fixtures import next_call
    expires=(datetime.now(UTC)+timedelta(seconds=30)).isoformat()
    manifest=freeze(db,ctx,expires_at=expires)
    ctx=next_call(db,ctx,"stats_query",2)
    args=dict(metric_id="rail.passenger_km",binding_id=None,geo=["HU","AT"],frequency="A",
        period_from="2010",period_to="2014",rollup_to=None,dim1=None,values1=[],dim2=None,values2=[],
        group_by=[],other_publishers="none",as_of=None)
    result=EvidenceTools(db,manifest_handle=manifest,expires_at=expires).call("stats_query",args,ctx)
    assert result["ok"],result
    return manifest,result["handle"],next_call(db,ctx,"render_widget",3),expires


def counts(db):
    return tuple(db.execute("SELECT count(*) FROM "+table).fetchone()[0]
                 for table in ("serve.derived_result","serve.widget_version"))


def test_live_render_derives_title_and_rejects_poison_before_commit(db,ctx):
    from railway_engine.tools.workspace.service import WorkspaceTools
    from railway_engine.widgets.versions import WidgetVersions
    manifest,handle,ctx,expires=live_source(db,ctx)
    versions=WidgetVersions(db)
    server=WorkspaceTools(versions,expires_at=expires,manifest_handle=manifest)
    before=counts(db)
    result=approved_call(server, "render_widget", {"handle":handle,"preset":"line","title":"Fabricated 999"},ctx)
    assert not result["ok"] and result["code"]=="INVALID_ARGUMENT"
    assert counts(db) == before
    result=approved_call(server, "render_widget", {"handle":handle,"preset":"line","title":None},ctx)
    assert result["ok"],result


def test_live_render_rejects_terminal_run(db,ctx):
    from railway_engine.tools.workspace.service import WorkspaceTools
    from railway_engine.widgets.versions import WidgetVersions
    from railway_engine.db.serving import ServingStore
    import psycopg
    manifest,handle,ctx,expires=live_source(db,ctx)
    before=counts(db)
    ServingStore(db).finish_run(ctx,ctx["agent_run_id"],{"status":"cancelled"})
    server=WorkspaceTools(WidgetVersions(db),expires_at=expires,manifest_handle=manifest)
    with pytest.raises(psycopg.errors.ObjectNotInPrerequisiteState), db.transaction():
        approved_call(server, "render_widget",{"handle":handle,"preset":"line","title":None},ctx)
    assert counts(db) == before
