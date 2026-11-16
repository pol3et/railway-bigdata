from copy import deepcopy

import pytest

from railway_engine.calculations import CalculationError
from railway_engine.tools.evidence.service import record_detail


def record(data, kind):
    return dict(id="r", kind=kind, lineage_key="synthetic", reading_id="reading", evidence_id="evidence",
        known_from="2026-01-01T00:00:00+00:00", recorded_at="2026-01-02T00:00:00+00:00",
        known_from_basis="captured", state="present", data=data)


def test_reported_money_keeps_exact_amount_grain_and_unknown_basis():
    from railway_engine.acquisition.projects.portfolio import money
    payload = money("57176627.0100", context="grant", grain="project", field="PROJECT_EU_FUNDING",
                    kind="contribution_reported") | {"id": "r", "label": "EU contribution as reported; finality unknown"}
    original = deepcopy(payload)
    result = record_detail(record(payload, "money_flow"), {"retention": "original_bytes"})
    assert result["payload"]["row"]["amount"] == "57176627.0100"
    assert result["payload"]["row"]["kind"] == "contribution_reported"
    assert result["payload"]["row"]["qualifiers"]["grain"] == "project"
    assert result["payload"]["row"]["price_basis"] == "unknown"
    assert result["statement_role"] is None
    assert payload == original


def test_inexact_json_decimal_is_refused():
    from railway_engine.acquisition.projects.portfolio import money
    payload = money("1.01", context="grant", grain="project", field="PROJECT_EU_FUNDING") | {"id": "r", "amount": 1.01}
    with pytest.raises(CalculationError):
        record_detail(record(payload, "money_flow"), {"retention": "original_bytes"})
