"""U01-U05: deterministic grouping policy and source validation."""

from copy import deepcopy
import pytest
from railway_engine.acquisition.stats.service import source_specs
from railway_engine.jobs.worker import JobError
from .support import fixture_inputs, hashes


def group(national=False):
    from railway_engine.acquisition.stats.grouping import StatisticsGrouping

    spec = source_specs()[int(national)]
    return StatisticsGrouping(spec, spec["source_id"])


def test_u01_manifest_pins_four_roles_without_capture_clocks():
    g = group()
    inputs = fixture_inputs()
    g.validate_inputs("rail_pa_total", inputs)
    body = g.manifest("rail_pa_total", hashes(inputs))
    assert len(body["inputs"]) == 4
    assert sorted(i["role"] for i in body["inputs"]) == [
        "codes",
        "data",
        "structure",
        "structure",
    ]
    assert all(i["version"] == "sha256:" + i["sha256"] for i in body["inputs"])
    assert body["recipe"]["settings"]["dataset"] == "rail_pa_total"
    assert body == g.manifest(
        "rail_pa_total", dict(reversed(list(hashes(inputs).items())))
    )
    assert "fetch_id" not in str(body) and "window" not in str(body)


def test_u03_ksh_has_only_data():
    g = group(True)
    inputs = fixture_inputs("sza0016")
    g.validate_inputs("sza0016", inputs)
    assert len(g.manifest("sza0016", hashes(inputs))["inputs"]) == 1
    assert set(g.expected) == {"sza0016:data"}


def test_enabled_freight_uses_the_complete_metadata_contract():
    g = group()
    inputs = fixture_inputs("rail_go_total")
    batch = g.validate_inputs("rail_go_total", inputs)
    assert {c.dimensions["unit"] for c in batch.cells} == {"THS_T", "MIO_TKM"}
    assert all(c.value_num == "100" for c in batch.cells)  # Synthetic K fixture.
    body = g.manifest("rail_go_total", hashes(inputs))
    assert sorted(i["role"] for i in body["inputs"]) == [
        "codes",
        "data",
        "structure",
        "structure",
    ]
    assert body["recipe"]["settings"]["dataset"] == "rail_go_total"


@pytest.mark.parametrize(
    "mode", ["empty", "missing", "dsd", "codes", "unknown", "toc", "async", "truncated"]
)
def test_u04_u05_u18_invalid_inputs_refused(mode):
    inputs = fixture_inputs()
    if mode == "empty":
        inputs["data"] = b""
    if mode == "missing":
        inputs.pop("toc")
    if mode == "dsd":
        inputs["structure"] = inputs["structure"].replace(b"RAIL_PA_TOTAL", b"WRONG")
    if mode == "codes":
        inputs["structure"] = inputs["structure"].replace(b"<Code ", b"<Other ")
    if mode == "unknown":
        inputs["structure"] = inputs["structure"].replace(b'id="AT"', b'id="XX"')
    if mode == "toc":
        inputs["toc"] = inputs["toc"].replace(b"<values>", b"<values>9")
    if mode == "async":
        inputs["data"] = b"<AsyncResponse><key>pending</key></AsyncResponse>"
    if mode == "truncated":
        inputs["data"] = inputs["data"][:500]
    with pytest.raises(JobError) as error:
        group().validate_inputs("rail_pa_total", inputs)
    assert error.value.code == (
        "GROUP_DATA_NOT_READY" if mode == "async" else "SOURCE_SCHEMA_CHANGED"
    )


def test_u18_suppression_is_retained():
    inputs = fixture_inputs()
    import xml.etree.ElementTree as ET

    assert b",10263,," in inputs["data"]
    inputs["data"] = inputs["data"].replace(b",10263,,", b",:,,C", 1)
    toc = ET.fromstring(inputs["toc"])
    count = toc.find("values")
    count.text = str(int(count.text) - 1)
    inputs["toc"] = ET.tostring(toc)
    batch = group().validate_inputs("rail_pa_total", inputs)
    cell = next(
        c
        for c in batch.cells
        if c.dimensions["geo"] == "AT"
        and c.dimensions["unit"] == "MIO_PKM"
        and c.period == "2010"
    )
    assert cell.value_num is None and cell.missing_reason == "suppressed"


def test_u10_policy_digest_ignores_schedule_but_not_requests():
    from railway_engine.acquisition.stats.grouping import StatisticsGrouping

    g = group()
    spec = deepcopy(g.spec)
    spec.update(refresh="changed schedule", rate_per_min=1, max_concurrent=1)
    assert StatisticsGrouping(spec, g.source_id).spec_digest == g.spec_digest
    spec["base_url"] += "/new"
    assert StatisticsGrouping(spec, g.source_id).spec_digest != g.spec_digest


@pytest.mark.parametrize(
    "datasets", [[], ["rail_pa_total", "rail_pa_total"], ["unknown"]]
)
def test_u04_empty_or_invalid_spec(datasets):
    from railway_engine.acquisition.stats.grouping import StatisticsGrouping

    spec = source_specs()[0] | {"datasets": datasets}
    with pytest.raises(JobError, match="GROUP_SPEC_INVALID"):
        StatisticsGrouping(spec, spec["source_id"])
