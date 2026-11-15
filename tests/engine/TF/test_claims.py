import pytest

from railway_engine.runtime.routing.checks import claim_template


def example(diagnostics):
    row = dict(row_id="r", values={"geo": "EU27", "difference": "10"},
               cells={"difference": {"cell_flags": ["partial"]}})
    result = dict(kind="analysis", columns=[dict(name="difference", unit_code="PKM")],
                  render_tables=dict(label="Passenger traffic", calculation=dict(
                      arguments=dict(recipe="difference", from_period="2020", to_period="2021"),
                      diagnostics=diagnostics)))
    return result, row


def test_partial_claim_requires_server_membership_wording():
    result, row = example([])
    with pytest.raises(ValueError):
        claim_template(result, row, "difference")


def test_matched_set_wording_replaces_whole_group_subject():
    label = "Matched reporting set (2/3 members): AT, HU"
    result, row = example([dict(code="MATCHED_GROUP", message=label, row_ids=["r"])])
    sentence = claim_template(result, row, "difference")
    assert sentence.startswith(label + ":")
    assert "EU27" not in sentence
