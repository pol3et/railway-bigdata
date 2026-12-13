"""Display changes never rewrite frozen widget specs, titles or replay hashes."""
from tests.engine.PA.helpers import approved_call

from copy import deepcopy

import pytest

from railway_engine.calculations import CalculationError
from railway_engine.runtime.routing.checks import check_widget
from railway_engine.tools.workspace.rendering import materialize
from railway_engine.widgets.versions import WidgetVersions, apply_patches, spec_hash


def test_saved_legacy_title_and_spec_hash_survive_render_and_replay(service, h):
    handle = h.source([("AT", "2010", "92930"), ("AT", "2011", "95000"), ("AT", "2012", "96162")])
    source = h.store.read_result(h.context, handle)
    legacy_title = "Rail statistics: AT (2010–2012)"
    first = approved_call(service, "render_widget", {"handle": handle, "preset": "line", "title": legacy_title},
                         h.ctx(None, control=True, origin="template"))
    assert first["ok"], first
    frozen = deepcopy(first["spec"])
    frozen_hash = first["version"]["spec_hash"]
    version_count = h.counts()
    reopened = WidgetVersions(h.conn)
    saved = reopened.read(h.context, frozen["id"], 1)
    rendered = materialize(reopened, saved, h.context)
    check_widget(rendered, source, reopened, h.context)
    assert rendered["spec"] == frozen and rendered["spec"]["title"] == legacy_title
    assert spec_hash(rendered["spec"]) == frozen_hash == rendered["version"]["spec_hash"]
    assert reopened.read(h.context, frozen["id"], 1)["spec"] == frozen
    assert h.counts() == version_count
    changed = service.control(h.ctx(1, control=True), frozen["id"], kind="view", preset="table", base_period=None)
    assert changed["ok"], changed
    replay = apply_patches(frozen, changed["version"]["operations"])
    assert spec_hash(replay) == changed["version"]["spec_hash"]
    restored = apply_patches(replay, changed["version"]["inverse_operations"])
    assert spec_hash(restored) == frozen_hash
    undone = service.undo(h.ctx(2, control=True, origin="undo"), frozen["id"], "call")
    assert undone["ok"] and undone["version"]["spec_hash"] == frozen_hash
    assert undone["spec"]["title"] == legacy_title
    forged = deepcopy(rendered)
    forged["spec"]["title"] = "Invented title"
    with pytest.raises(CalculationError, match="title"):
        check_widget(forged, source, reopened, h.context)


def test_single_point_materialization_has_no_invented_change(service, h):
    result = approved_call(service, "render_widget", {
        "handle": h.source([("AT", "2025", "96162")]), "preset": "key_number", "title": "Saved title",
    }, h.ctx(None, control=True, origin="template"))
    assert result["ok"], result
    full = materialize(service, result, h.context)
    fields = full["presentation"]["render_tables"]["annotations"][0]["values"]
    assert fields["_vw_first_period"] == fields["_vw_last_period"] == "2025"
    assert fields["_vw_first_value"] == fields["_vw_last_value"] == "96162"
    assert fields["_vw_difference"] is fields["_vw_percent_change"] is None
    assert fields["_vw_observed"] == fields["_vw_expected"] == 1
    assert "96,162" in fields["_vw_text"] and "Only one year observed; change unavailable." in fields["_vw_text"]
