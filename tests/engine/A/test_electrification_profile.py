"""Real saved CSV + independently authored oracle; no HTTP or database calls."""
import gzip
import hashlib
import json
from pathlib import Path

import pytest

from railway_engine.acquisition.stats.common import SchemaDrift
from railway_engine.acquisition.stats.recipes import validate_package, decode_recipe
from railway_engine.acquisition.stats.registry import resolve

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "tests/fixtures/A/rail_if_line_tr"


def retained():
    package = json.loads((FIXTURE / "manifest.json").read_text())
    recipe, profile, captures = validate_package(package)
    data = gzip.decompress((FIXTURE / "data.csv.gz").read_bytes())
    structure = gzip.decompress((FIXTURE / "structure.xml.gz").read_bytes())
    by_role = {r["role"]:r for r in recipe.config["requests"]}
    assert hashlib.sha256(data).hexdigest() == captures[by_role["data"]["item_key"]]["sha256"]
    assert hashlib.sha256(structure).hexdigest() == by_role["structure"]["sha256"]
    return data, {hashlib.sha256(structure).hexdigest():structure}, recipe, profile


def test_retained_profile_preserves_complete_native_axes_and_imputation():
    data, bundle, recipe, profile = retained()
    batch = decode_recipe(data, bundle, profile, recipe)
    assert len(batch.cells) == 210
    assert len({c.series_key for c in batch.cells}) == 6
    assert {c.dimensions["geo"] for c in batch.cells} == {"AT", "HU"}
    assert {c.period for c in batch.cells} == {str(y) for y in range(1990, 2025)}
    assert list(batch.cells[0].dimensions) == ["freq", "tra_infr", "n_tracks", "unit", "geo"]
    assert profile.config["flag_policy"] == "publisher-flags/2"
    imputed = [c for c in batch.cells if "i" in c.flags]
    assert len(imputed) == 21
    assert all(c.dimensions["geo"] == "AT" and "2003" <= c.period <= "2009" for c in imputed)
    assert all(c.value_status == "estimated_publisher" for c in imputed)


def test_full_output_matches_independent_frozen_oracle():
    data, bundle, recipe, profile = retained()
    expected = json.loads((FIXTURE / "oracle.json").read_text())
    actual = decode_recipe(data, bundle, profile, recipe)
    assert actual.artifact_sha == expected["data_sha256"]
    assert len(actual.cells) == len(expected["cells"])
    for cell, oracle in zip(actual.cells, expected["cells"]):
        for field in oracle:
            assert getattr(cell, field) == oracle[field], (cell.period, cell.dimensions, field)


def test_manually_inspected_historical_endpoints_are_not_parser_generated():
    data, bundle, recipe, profile = retained()
    cells = {(c.dimensions["geo"], c.period, c.dimensions["tra_infr"]):c for c in decode_recipe(data, bundle, profile, recipe).cells}
    expected = {
        ("AT", "1990", "RL_ELC"):"3246", ("AT", "1990", "RL_NELC"):"2378", ("AT", "1990", "TOTAL"):"5624",
        ("HU", "1990", "RL_ELC"):"2249", ("HU", "1990", "RL_NELC"):"5523", ("HU", "1990", "TOTAL"):"7772",
        ("AT", "2024", "RL_ELC"):"4161", ("AT", "2024", "RL_NELC"):"1463", ("AT", "2024", "TOTAL"):"5624",
        ("HU", "2024", "RL_ELC"):"3367", ("HU", "2024", "RL_NELC"):"4070", ("HU", "2024", "TOTAL"):"7437",
    }
    assert {key:cells[key].value_num for key in expected} == expected


def test_every_source_cell_locator_replays_exact_raw_value():
    data, bundle, recipe, profile = retained()
    for cell in decode_recipe(data, bundle, profile, recipe).cells:
        window = resolve(data, profile, cell.locator, dict(rows_before=0, rows_after=0, columns=[]))
        r, c = window["focus"]["r"], window["focus"]["c"]
        assert window["rows"][r][c] == cell.value_raw
        assert all(window["rows"][r][window["header"].index(k)] == v for k,v in cell.locator["key"].items())
        assert "imputed" in window["flags_legend"]["i"].lower()


def test_changed_metadata_is_refused_instead_of_fetched():
    data, bundle, recipe, profile = retained()
    corrupted = {key:value + b" " for key,value in bundle.items()}
    with pytest.raises(SchemaDrift):
        decode_recipe(data, corrupted, profile, recipe)


def test_catalogue_package_is_an_unapplied_proposal():
    proposal = json.loads((ROOT / "config/catalogue/proposals/rail_if_line_tr.json").read_text(encoding="utf-8"))
    assert proposal["status"] == "proposed" and proposal["applied_to_database"] is False
    assert all(row["status"] == "proposed" for rows in proposal["tables"].values() for row in rows)
    assert {r["native_filter"]["tra_infr"] for r in proposal["tables"]["metric_binding"]} == {"TOTAL", "RL_ELC", "RL_NELC"}
    assert all(r["measure_kind"] == "stock" and r["time_rollup"] == "none"
               for r in proposal["tables"]["column_semantics"])
