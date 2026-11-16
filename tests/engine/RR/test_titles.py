from copy import deepcopy

import pytest

from railway_engine.runtime.routing.checks import derived_title
from tests.engine.TE.conftest import db, ctx  # noqa: F401


@pytest.mark.parametrize("code,name", [("AT", "Austria"), ("HU", "Hungary"), ("DE", "Germany"), ("ZZ", "ZZ")])
def test_new_titles_use_reviewed_country_names(code, name):
    result = {"data": [{"values": {"geo": code, "period": period}} for period in ("2004", "2025")],
              "render_tables": {"label": "Rail freight tonnes"}}
    before = deepcopy(result)
    assert derived_title(result) == f"Rail freight tonnes: {name}, 2004–2025"
    assert result == before


def test_single_period_and_multiple_country_titles():
    result = {"data": [{"values": {"geo": code, "period": "2025"}} for code in ("HU", "AT", "DE")],
              "render_tables": {"label": "Rail freight tonnes"}}
    assert derived_title(result) == "Rail freight tonnes: Austria, Germany, Hungary, 2025"


def test_both_widget_checks_accept_frozen_legacy_and_new_titles(db, ctx):
    from tests.engine.BT.fixtures import frozen_results
    from tests.engine.TF.fixtures import next_call
    from railway_engine.runtime.loop.statistics_scope import check_chart
    from railway_engine.runtime.routing.checks import check_widget
    from railway_engine.runtime.routing.statistics import ScopeError
    from railway_engine.widgets.versions import WidgetVersions
    from railway_engine.tools.workspace.rendering import materialize
    from railway_engine.calculations import CalculationError

    scope, source, _, manifest = frozen_results(db, ctx)
    versions = WidgetVersions(db)
    versions.manifest = manifest
    for seq, title in enumerate(("Rail passenger-kilometres: AT, HU (2010–2014)",
                                "Rail passenger-kilometres: Austria, Hungary, 2010–2014"), 2):
        render_context = next_call(db, ctx, "render_widget", seq)
        result = versions.call("render_widget", {"handle": source["handle"], "preset": "line", "title": title},
                               render_context)
        assert result["ok"], result
        full = materialize(versions, result, ctx)
        ref = {"widget_id": full["spec"]["id"], "version": 1}
        check_widget(full, source, versions, ctx)
        check_chart(scope, full, source, ref)
        full["spec"]["title"] = "Rail passenger-kilometres: Germany, 2010–2014"
        with pytest.raises(CalculationError, match="title"):
            check_widget(full, source, versions, ctx)
        with pytest.raises(ScopeError, match="title"):
            check_chart(scope, full, source, ref)
