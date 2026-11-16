"""U1–U4, U9, U23: strict, independent truth and JSON intake."""
from copy import deepcopy
import pytest
from railway_engine.evaluation.checkpoint.contracts import validate, load_json, draft_from_case

def test_truth_independent_and_typed(truth):
    validate("golden-case-v2", truth)
    for kind, value, unit, tolerance in [("date", "2024-02-29", "day", "1"),
            ("entity", truth["confirmed_by"], "entity", "0")]:
        t = deepcopy(truth)
        t["targets"][0].update(kind=kind, value=value, unit=unit, tolerance=tolerance)
        validate("golden-case-v2", t)
    truth["expected_answer"] = {}
    with pytest.raises(ValueError, match="expected_answer"):
        validate("golden-case-v2", truth)

def test_draft_has_no_truth(truth):
    draft = draft_from_case(truth)
    validate("golden-draft", draft)
    assert draft["targets"] is None and draft["answerable"] is None
    assert draft["pool"] == truth["pool"]
    with pytest.raises(ValueError):
        validate("golden-case-v2", draft)

@pytest.mark.parametrize("field,value", [("value", "NaN"), ("value", 1.2),
    ("tolerance", "-1"), ("unit", "invented-unit")])
def test_strict_numeric_values(truth, field, value):
    truth["targets"][0][field] = value
    with pytest.raises(ValueError, match="targets"):
        validate("golden-case-v2", truth)

def test_calendar_date_rejected(truth):
    truth["targets"][0].update(kind="date", value="2023-02-29", unit="day", tolerance="0")
    with pytest.raises(ValueError):
        validate("golden-case-v2", truth)

def test_set_pool_and_confirmation(truth):
    truth["set_role"] = "sealed_final"
    with pytest.raises(ValueError):
        validate("golden-case-v2", truth)
    truth.update(pool="golden_core", human_confirmed=False)
    with pytest.raises(ValueError):
        validate("golden-case-v2", truth)

@pytest.mark.parametrize("raw", ['{"x":1,"x":2}', '{"x":NaN}', '{'])
def test_bad_json_rejected(raw):
    with pytest.raises(ValueError):
        load_json(raw)

def test_return_size_limit():
    with pytest.raises(ValueError, match="20 MiB"):
        load_json(' ' * (20*1024*1024+1))

def test_cli_incomplete_and_unavailable(tmp_path,monkeypatch):
    from railway_engine.evaluation.checkpoint.cli import main
    path=tmp_path/'bad.json';path.write_text('{}')
    assert main(['import','--return',str(path)])==2
    monkeypatch.delenv('RAIL_DATABASE_URL',raising=False)
    path.write_text((__import__('pathlib').Path(__file__).resolve().parents[2]/'fixtures/EH/return.json').read_text())
    assert main(['import','--return',str(path)])==78


def test_widget_contract_resolves_tool_schema_references():
    from test_effects import snapshot
    from railway_engine.evaluation.checkpoint.contracts import validate
    assert validate('widget',snapshot()['spec'])['version']==1
