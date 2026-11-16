"""Property-style replay over real IR, including changes between JSON types."""
import json
from copy import deepcopy
from itertools import product

import pytest

from railway_engine.calculations.contracts import validator
from railway_engine.calculations import CalculationError
from railway_engine.widgets.versions.patches import apply_patches, content, diff, validate
from railway_engine.widgets.versions.projection import project
from tests.engine.VW.fixtures import ROOT, comparison, execution, source


def assert_round_trip(before, after):
    old, new = deepcopy(before), deepcopy(after)
    patches = diff(before, after)
    for patch in patches:
        validator("schema/widget.schema.json#/$defs/PrimitivePatch").validate(patch)
    actual = apply_patches(content(before), patches)
    assert json.dumps(actual, sort_keys=True) == json.dumps(content(after), sort_keys=True)
    assert before == old and after == new


COMPILED_PAIRS = sorted({pair for family in (("key_number", "bar", "table"),
                                            ("line", "bar", "table"),
                                            ("source_comparison", "table"))
                         for pair in product(family, repeat=2)})


@pytest.mark.parametrize("left,right", COMPILED_PAIRS)
def test_real_compiled_ir_round_trip(left, right):
    views = [json.loads((ROOT / f"tests/fixtures/VW/{p}.json").read_text())["view"] for p in (left, right)]
    # IR alone avoids changing the independent answer's slots/source metadata.
    assert_round_trip({"view": {"ir": views[0]["ir"]}}, {"view": {"ir": views[1]["ir"]}})


@pytest.mark.parametrize("left,right", product(("key_number", "line", "bar", "table", "source_comparison"), repeat=2))
def test_real_stored_ir_round_trip(left, right):
    def view(preset):
        src = comparison() if preset == "source_comparison" else source()
        if preset == "key_number":
            src = source(src.table[:1])
        return project(preset, execution(src), src)
    assert_round_trip({"view": view(left)}, {"view": view(right)})


def shapes():
    src = source()
    view = project("line", execution(src), src)
    encoding = view["ir"]["layers"][0]["encoding"]["y"]
    layer = view["ir"]["layers"][0]
    return [None, "value", True, False, 0, 1, 0.5, {}, [], encoding,
            [layer], [layer, layer], ["value"], [0, 1.5], [None, encoding, []],
            {"0": {}, "a/b~c": [[], {}]}]


@pytest.mark.parametrize("left,right", product(range(16), repeat=2))
def test_ir_shape_changes_round_trip(left, right):
    values = shapes()
    assert_round_trip({"view": {"ir": values[left]}}, {"view": {"ir": values[right]}})


def test_absent_empty_containers_and_typed_scalar_equality():
    for value in shapes():
        assert_round_trip({"view": {}}, {"view": {"new": value}})
        assert_round_trip({"view": {"new": value}}, {"view": {}})
    assert_round_trip({"view": {"ir": [True]}}, {"view": {"ir": [1]}})
    assert_round_trip({"view": {"ir": {"zero": False}}}, {"view": {"ir": {"zero": 0}}})


def test_patch_contract_rejects_untyped_objects():
    check = validator("schema/widget.schema.json#/$defs/PrimitivePatch")
    assert not check.is_valid(dict(op="replace", item_id="main", path="/view/ir", value={"arbitrary": True}))


def test_validation_reports_the_offending_patch_path():
    path = "/view/ir/layers/0/encoding/text"
    with pytest.raises(CalculationError) as caught:
        validate("schema/widget.schema.json#/$defs/PrimitivePatch",
                 dict(op="replace", item_id="main", path=path, value={"field": "value"}))
    assert caught.value.code == "INVALID_ARGUMENT"
    assert caught.value.field == path
    assert "frozen contract" not in str(caught.value)


def test_numeric_widget_fields_round_trip():
    before = {"view": {"slots": {"decimals": 1}}, "layout_hints": {"pref_cols": 3, "aspect": None}}
    after = {"view": {"slots": {"decimals": 2}}, "layout_hints": {"pref_cols": 6, "aspect": 1.5}}
    assert_round_trip(before, after)
    assert_round_trip(after, before)


@pytest.mark.parametrize("patch", [None, 3, [], "replace"])
def test_malformed_patch_returns_validation_error(patch):
    with pytest.raises(CalculationError) as caught:
        apply_patches({}, [patch])
    assert caught.value.code == "INVALID_ARGUMENT"
