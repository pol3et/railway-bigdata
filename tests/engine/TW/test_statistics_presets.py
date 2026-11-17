"""Pure live preset guard; no database or model calls."""

import pytest

from railway_engine.calculations import CalculationError
from railway_engine.tools.workspace import service


def check(source, preset):
    guard = getattr(service, "check_preset", None)
    assert callable(guard), "Statistics source preset guard is missing"
    return guard(source, preset)


@pytest.mark.parametrize("preset", ["line", "bar", "table", "key_number"])
def test_native_statistics_allow_checked_views(preset):
    check({"kind": "stats_query", "render_tables": {}}, preset)


@pytest.mark.parametrize("source", [
    {"kind": "passage_window", "render_tables": {}},
    {"kind": "record_detail", "render_tables": {"project_detail": {"id": "fixture"}}},
])
def test_document_and_project_sources_still_require_table(source):
    check(source, "table")
    with pytest.raises(CalculationError, match="checked preset"):
        check(source, "bar")
