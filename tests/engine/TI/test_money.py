from copy import deepcopy

import pytest

from B.test_projects import SOURCE, SHA, csv_bytes
from railway_engine.acquisition.projects import portfolio as p


@pytest.mark.parametrize("kind,field,grain", [
    ("projects", "PROJECT_EU_FUNDING", "project"),
    ("beneficiaries", "EU_CONTRIBUTION", "participant"),
])
def test_u15_reported_contribution_preserves_source_meaning(kind, field, grain):
    flow = next(r for r in p.parse_csv(csv_bytes(kind, **{field: "0.0100"}), kind, SHA, SOURCE)
                if r.table == "fact.money_flow")
    assert flow.payload["kind"] == "contribution_reported"
    assert flow.payload["amount_raw"] == flow.payload["amount"] == "0.0100"
    assert flow.payload["currency_source"] == "programme_rule"
    assert flow.payload["qualifiers"] == {"grain": grain, "scope": field, "condition": None}
    assert flow.payload["price_basis"] == flow.payload["vat_basis"] == "unknown"
    assert flow.payload["valid_period"] is None
    assert flow.locator["column"] == field


def events():
    first = dict(p.money("9007199254740993.0000000000001", context="grant-a", grain="project",
                         field="PROJECT_EU_FUNDING"), id="event-a", price_basis="current",
                 vat_basis="exclusive", valid_period="[2020-01-01,2021-01-01)")
    return [first, dict(first, id="event-b", context_id="grant-b", amount="0.0000000000002")]


def test_u16_decimal_sum_disjoint_comparable_events():
    assert p.money_total(events(), grain="project") == "9007199254740993.0000000000003"


@pytest.mark.parametrize("change", [
    {"kind": "payment"}, {"currency": "USD"}, {"price_basis": "constant"},
    {"price_basis": "unknown"}, {"price_base_year": 2010}, {"vat_basis": "inclusive"},
    {"vat_basis": "unknown"}, {"valid_period": None},
    {"valid_period": "[2021-01-01,2022-01-01)"}, {"id": "event-a"},
    {"context_id": "grant-a"},
    {"qualifiers": {"grain": "participant", "scope": "EU_CONTRIBUTION", "condition": None}},
    {"qualifiers": {"grain": "project", "scope": "OTHER", "condition": None}},
])
def test_u17_incompatible_or_duplicate_selected_events_refuse(change):
    selected = events()
    selected[1].update(change)
    with pytest.raises(ValueError):
        p.money_total(selected, grain="project")


def test_single_unknown_basis_value_is_still_citable():
    value = p.money("12.30", context="grant", grain="project", field="PROJECT_EU_FUNDING")
    original = deepcopy(value)
    assert p.money_total([value], grain="project") == "12.30"
    assert value == original


def test_v1_remains_explicitly_replayable():
    records = list(p.parse_csv(csv_bytes("projects"), "projects", SHA, SOURCE, parser_version="1"))
    assert next(r.payload["kind"] for r in records if r.table == "fact.money_flow") == "commitment"
    assert {r.parser_version for r in records} == {"1"}


def test_cinea_version_does_not_relabel_notice_parser():
    from pathlib import Path
    from railway_engine.acquisition.projects import notices
    records = list(notices.parse_notice(Path("tests/fixtures/B/notice.xml").read_bytes(), SHA, SOURCE))
    assert records
    assert {r.parser_version for r in records} == {"1"}
