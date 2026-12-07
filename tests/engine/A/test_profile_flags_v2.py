"""Explicit publisher semantics, while frozen flag policy v1 stays unchanged."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from railway_engine.acquisition.stats.common import SchemaDrift
from railway_engine.acquisition.stats.registry import Profile, decode, resolve

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures/A/station_counts/manifest.json"


def config():
    result = json.loads(FIXTURE.read_text())["profile"]
    result["flag_policy"] = "publisher-flags/2"
    result["flag_rules"] = {
        "i": {"value_status":"estimated_publisher", "missing_reason":None, "cell_flags":[]},
        "p": {"value_status":"provisional", "missing_reason":None, "cell_flags":[]},
        "c": {"value_status":None, "missing_reason":"suppressed", "cell_flags":[]},
        "b": {"value_status":"observed", "missing_reason":None, "cell_flags":["break"]},
    }
    return result


def read(value, flags, profile=None):
    profile = profile or Profile.from_config(config())
    data = f"Year;Area;Operator;Count;Flag\n2024;AT;rail;{value};{flags}\n".encode()
    return decode(data, {}, profile).cells[0]


def test_imputed_value_remains_exact_and_is_an_estimate():
    profile = Profile.from_config(config())
    assert profile.config["flag_policy"] == "publisher-flags/2"
    cell = read("1 234,500", "i", profile)
    assert cell.value_num == "1234.500" and cell.value_raw == "1 234,500"
    assert cell.value_status == "estimated_publisher"
    assert cell.flags == ["i"]


def test_explicit_flag_rules_have_a_distinct_retained_identity():
    first = config()
    second = deepcopy(first)
    second["flag_rules"]["i"]["value_status"] = "provisional"
    assert Profile.from_config(first).full_digest != Profile.from_config(second).full_digest
    assert Profile.from_config(first).processor_version == "2"


@pytest.mark.parametrize("flag", ["x", "unknown", "pi"])
def test_unreviewed_codes_are_refused_not_split_or_guessed(flag):
    with pytest.raises(SchemaDrift, match="Unknown publisher flag semantics"):
        read("12", flag)


def test_multiple_explicit_flags_preserve_source_tokens_and_break():
    cell = read("12", "p i b")
    assert cell.flags == ["p", "i", "b"]
    assert cell.value_status == "estimated_publisher"
    assert cell.cell_flags == ["break"]


def test_explicit_suppression_and_numeric_conflict():
    cell = read("", "c")
    assert cell.value_num is None and cell.missing_reason == "suppressed"
    assert cell.value_status is None and cell.flags == ["c"]
    with pytest.raises(SchemaDrift, match="Numeric value conflicts with missing flag"):
        read("12", "c")


def test_unflagged_value_keeps_ordinary_observed_status():
    cell = read("12", "")
    assert cell.value_status == "observed" and cell.flags == []


def test_version_one_still_refuses_imputation_code():
    original = json.loads(FIXTURE.read_text())["profile"]
    with pytest.raises(SchemaDrift, match="Unknown publisher flag semantics"):
        read("12", "i", Profile.from_config(original))


def test_numeric_and_missing_effects_cannot_be_declared_together():
    value = config()
    value["flag_rules"]["i"]["missing_reason"] = "suppressed"
    with pytest.raises(SchemaDrift):
        Profile.from_config(value)


def test_version_two_window_legend_comes_from_its_retained_profile():
    value = config()
    value["flag_rules"]["i"]["label"] = "Imputed value"
    profile = Profile.from_config(value)
    data = b"Year;Area;Operator;Count;Flag\n2024;AT;rail;12;i\n"
    cell = decode(data, {}, profile).cells[0]
    window = resolve(data, profile, cell.locator, dict(rows_before=0, rows_after=0, columns=[]))
    assert window["flags_legend"]["i"] == "Imputed value"
