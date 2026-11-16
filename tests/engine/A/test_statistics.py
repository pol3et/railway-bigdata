"""Publisher extracts; the plan supplies the hand-checked numeric oracles."""

import hashlib
import io
import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures/A"


def parsed(name):
    from railway_engine.acquisition.stats import parse_bytes

    dataset = {
        "annual": "rail_pa_total",
        "quarterly": "rail_pa_quartal",
        "national": "sza0016",
    }[name]
    return parse_bytes((FIXTURES / f"{name}.csv").read_bytes(), dataset)


def cell(batch, country, period, unit="MIO_PKM"):
    return next(
        x
        for x in batch.cells
        if x.dimensions["geo"] == country
        and x.dimensions["unit"] == unit
        and x.period == period
    )


def test_annual_golden_cells_and_all_missing_years():
    batch = parsed("annual")
    for country, year, value in [
        ("AT", "2010", "10263"),
        ("AT", "2023", "14435"),
        ("HU", "2010", "7653"),
        ("HU", "2014", "7710"),
        ("EU27_2020", "2011", "363380"),
    ]:
        c = cell(batch, country, year)
        assert (c.value_num, c.value_status, c.missing_reason) == (
            value,
            "observed",
            None,
        )
    for year in range(2015, 2024):
        c = cell(batch, "HU", str(year))
        assert (c.value_num, c.value_status, c.missing_reason) == (
            None,
            None,
            "suppressed",
        )
        assert c.flags == ["C"]
    assert cell(batch, "EU27_2020", "2010").missing_reason == "suppressed"
    assert batch.counters["flags_collected"] == 1


def test_quarterly_break_flag():
    batch = parsed("quarterly")
    c = cell(batch, "HU", "2023-Q2")
    assert (c.value_num, c.value_status, c.flags, c.cell_flags) == (
        "2607",
        "observed",
        ["b"],
        ["break"],
    )
    assert c.valid_period == {"start": "2023-04-01", "end": "2023-07-01"}
    assert not any(x.dimensions["freq"] == "A" for x in batch.cells)


def test_national_two_train_columns():
    batch = parsed("national")
    assert len(batch.cells) == 50
    assert {x.dimensions["unit"] for x in batch.cells} == {"MIO_PAS", "MIO_PKM"}
    assert all(
        x.population_note == "Interurban passenger transport" for x in batch.cells
    )
    assert cell(batch, "HU", "2010").value_num == "7692"
    assert cell(batch, "HU", "2014").value_num == "7738"
    assert cell(batch, "HU", "2023").value_num == "10403"
    assert cell(batch, "HU", "2001", "MIO_PAS").value_num == "161.7"
    assert cell(batch, "HU", "2001", "MIO_PAS").value_raw == "161,7"
    assert cell(batch, "HU", "2024").value_num == "15006"
    assert any(
        x["code"] == "possible_break" and x["period"] == "2024"
        for x in batch.diagnostics
    )


def test_not_applicable_not_counted_gap():
    from railway_engine.acquisition.stats import parse_bytes

    text = "DATAFLOW,LAST UPDATE,freq,unit,geo,TIME_PERIOD,OBS_VALUE,OBS_FLAG,CONF_STATUS\nESTAT:RAIL_PA_TOTAL(1.0),x,A,MIO_PKM,HU,2023,,z,\n"
    batch = parse_bytes(text.encode(), "rail_pa_total")
    assert batch.cells[0].missing_reason == "not_applicable"
    assert batch.cells[0].flags == ["z"]
    assert batch.counters["not_applicable"] == 1
    assert batch.counters["gaps"] == 0
    assert batch.counters["expected_cells"] == 0


def test_unknown_schema_pauses_source():
    from railway_engine.acquisition.stats import SchemaDrift, parse_bytes

    b = (FIXTURES / "annual.csv").read_bytes().replace(b"OBS_FLAG", b"NEW_FLAG", 1)
    with pytest.raises(SchemaDrift) as error:
        parse_bytes(b, "rail_pa_total")
    assert error.value.code == "SOURCE_SCHEMA_CHANGED"
    assert error.value.pause_source is True


def test_semantic_counts_reconcile():
    from railway_engine.acquisition.stats import reconcile

    b = parsed("quarterly")
    assert (
        b.counters["source_rows"]
        == b.counters["source_values"] + b.counters["source_missing"]
    )
    assert (
        b.counters["observations"]
        == b.counters["source_rows"] + b.counters["absent_cells"]
    )
    assert reconcile(b, b.counters["source_values"])["matches"] is True
    assert reconcile(b, b.counters["source_values"] + 1)["matches"] is False
    for name, entry in json.loads((FIXTURES / "manifest.json").read_text()).items():
        assert (
            hashlib.sha256((FIXTURES / (name + ".csv")).read_bytes()).hexdigest()
            == entry["fixture_sha256"]
        )


@pytest.mark.parametrize(
    "raw,status,reason,flags",
    [
        ("1.2300", "observed", None, []),
        ("", "provisional", None, ["p"]),
        ("", "estimated_publisher", None, ["ep"]),
        ("", None, "suppressed", ["C"]),
        ("", None, "not_observed", []),
    ],
)
def test_publisher_mapping(raw, status, reason, flags):
    from railway_engine.acquisition.stats import map_value

    # Status flags are tested with a value; confidentiality with an empty value.
    value = raw if raw else ("12" if status else "")
    got = map_value(
        value, "".join(flags) if flags != ["C"] else "", "C" if flags == ["C"] else ""
    )
    assert (got["value_status"], got["missing_reason"]) == (status, reason)
    assert got["flags"] == flags


def test_locator_round_trip():
    from railway_engine.acquisition.stats import decode_window

    b = (FIXTURES / "national.csv").read_bytes()
    batch = parsed("national")
    c = cell(batch, "HU", "2023")
    window = decode_window(
        io.BytesIO(b), c.locator, {"rows_before": 1, "rows_after": 1, "columns": []}
    )
    assert window["rows"][window["focus"]["r"]][window["focus"]["c"]] == "10 403"
    assert "2023" in window["rows"][window["focus"]["r"]]


def test_discovery_all_country_metadata_and_adapter_contract():

    from railway_engine.acquisition.stats import StatisticsAdapter, source_specs

    for spec in source_specs():
        adapter = StatisticsAdapter(spec["source_id"])
        refs = list(adapter.discover(None, spec, None))
        assert all(
            set(x)
            == {
                "item_key",
                "url",
                "method",
                "params",
                "upstream_version",
                "expected_media",
                "size_hint",
                "member_of",
            }
            for x in refs
        )
        assert not any("geo" in x["params"] for x in refs)
        assert any("data" in x["item_key"] for x in refs)


def test_toc_counts_and_version_signals():
    from railway_engine.acquisition.stats import read_toc

    entries = read_toc((FIXTURES / "rail_pa_total-toc.xml").read_bytes())
    assert entries["rail_pa_total"] == {
        "values": 1328,
        "last_update": "29.10.2026",
        "last_modified": "29.10.2026",
        "start": "2004",
        "end": "2025",
    }


@pytest.mark.parametrize(
    "change", ["duplicate", "frequency", "number", "unknown_unit", "flag_conflict"]
)
def test_invalid_publisher_cells_fail_closed(change):
    from railway_engine.acquisition.stats import SchemaDrift, parse_bytes

    text = "DATAFLOW,LAST UPDATE,freq,unit,geo,TIME_PERIOD,OBS_VALUE,OBS_FLAG,CONF_STATUS\nESTAT:RAIL_PA_TOTAL(1.0),x,A,MIO_PKM,HU,2023,12,,\n"
    if change == "duplicate":
        text += text.splitlines(True)[1]
    elif change == "frequency":
        text = text.replace(",A,", ",Q,")
    elif change == "number":
        text = text.replace(",12,", ",NaN,")
    elif change == "unknown_unit":
        text = text.replace("MIO_PKM", "UNKNOWN")
    elif change == "flag_conflict":
        text = text.replace(",12,,", ",12,z,")
    with pytest.raises(SchemaDrift):
        parse_bytes(text.encode(), "rail_pa_total")


def test_absent_period_is_explicit_null_without_substitution():
    from railway_engine.acquisition.stats import parse_bytes

    text = "DATAFLOW,LAST UPDATE,freq,unit,geo,TIME_PERIOD,OBS_VALUE,OBS_FLAG,CONF_STATUS\nESTAT:RAIL_PA_TOTAL(1.0),x,A,MIO_PKM,HU,2014,7710,,\nESTAT:RAIL_PA_TOTAL(1.0),x,A,MIO_PKM,AT,2016,100,,\n"
    batch = parse_bytes(text.encode(), "rail_pa_total")
    assert (
        cell(batch, "HU", "2015").value_num,
        cell(batch, "HU", "2015").missing_reason,
    ) == (None, "not_observed")
    assert cell(batch, "HU", "2015").attributes["row_absent"]


def test_structure_unknown_dimension_pauses():
    from railway_engine.acquisition.stats import SchemaDrift, structure_codes

    text = b'<Structure><DataStructure id="RAIL_PA_TOTAL"><Dimension id="freq"/><Dimension id="NEW"/></DataStructure></Structure>'
    with pytest.raises(SchemaDrift):
        structure_codes(text, "rail_pa_total")


def test_structured_fetch_continuation_keeps_native_parser_and_skips_metadata():
    from jsonschema import Draft202012Validator, FormatChecker

    from railway_engine.acquisition.stats import source_specs
    from railway_engine.acquisition.stats.adapter import continuations_for

    spec = source_specs()[0]
    handoff = {
        "source_url": spec["base_url"] + "/sdmx/2.1/data/rail_pa_total",
        "artifact_sha256": "a" * 64,
        "captured_at": "2026-11-15T10:00:00+00:00",
        "input_manifest_sha": "b" * 64,
        "fetch_id": "10000000-0000-4000-8000-000000000001",
    }
    continuation = continuations_for(spec, spec["source_id"])
    children = list(continuation(handoff))
    assert len(children) == 1
    assert children[0]["processor_key"] == "acq.stats_parse@1"
    payload = children[0]["payload"]
    assert payload["parser_id"] == "rail_pa_total"
    assert payload["source_id"] == spec["source_id"]
    assert payload["captured_at"] == "2026-11-15T10:00:00Z"
    from railway_engine.documents.publication.lineage import config_digest

    assert payload["config_digest"] == config_digest(
        parsed("annual").config_digest, "b" * 64
    )
    schema = json.loads(
        (FIXTURES.parents[1] / "../contracts/jobs/acq.stats_parse.payload.schema.json")
        .resolve()
        .read_text()
    )
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)
    assert list(continuation(handoff | {"source_url": spec["toc_url"]})) == []
