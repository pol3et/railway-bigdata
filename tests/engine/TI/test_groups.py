from copy import deepcopy

import pytest

from V.helpers import analyze_args, append, cell, index, source, uid, values
from railway_engine.calculations import CalculationError


def proof(*, observed=24, expected=27, origin="computed_group"):
    return dict(origin=origin, published_series_id="published-group" if origin == "published_group" else None,
                definition_id="quantity-v1",
                expected_member_ids={p: [f"M{i:02}" for i in range(expected)] for p in ("2010", "2023")},
                observed_member_ids={p: [f"M{i:02}" for i in range(observed)] for p in ("2010", "2023")})


def classify(p, periods=("2010", "2023")):
    from railway_engine.calculations.group_scope import classify_group
    return classify_group(p, periods)


@pytest.mark.parametrize("origin", ["computed_group", "published_group"])
def test_u19_complete_or_published_group(origin):
    result = classify(proof(observed=27, origin=origin))
    assert result["scope"] == "whole"
    assert "group" in result["label"].lower()


def test_u20_twenty_four_of_twenty_seven_never_whole():
    result = classify(proof())
    assert result["scope"] == "matched"
    assert result["members"] == [f"M{i:02}" for i in range(24)]
    assert "24/27" in result["label"] and "M23" in result["label"]
    assert result["coverage"]["2010"]["observed"] == 24


@pytest.mark.parametrize("mode", ["missing", "empty", "unequal", "definition_membership", "duplicate", "unknown_key"])
def test_u21_no_rematching_or_unproven_membership(mode):
    p = proof()
    if mode == "missing":
        p = None
    elif mode == "empty":
        p["observed_member_ids"]["2010"] = []
    elif mode == "unequal":
        p["observed_member_ids"]["2023"][-1] = "M24"
    elif mode == "definition_membership":
        p["expected_member_ids"]["2023"][-1] = "M99"
    elif mode == "duplicate":
        p["observed_member_ids"]["2023"].append("M00")
    else:
        p["weight_fraction"] = "0.91"
    assert classify(p)["scope"] == "unsupported"


@pytest.mark.parametrize("observed,scope", [(1, "unsupported"), (2, "matched")])
def test_u22_exact_two_thirds_display_floor(observed, scope):
    assert classify(proof(observed=observed, expected=3))["scope"] == scope


def grouped(p=None):
    result = source([("A", "2010", cell("20", flags=["partial"])),
                   ("A", "2023", cell("30", flags=["partial"]))],
                  group_proofs={'{"geo":"A"}': p or proof()})
    for row in result.table:
        result.row_lineage[row["row_id"]] += [
            dict(record_id=uid(row["row_id"] + member), role="member", step_id=None, decision_id=None)
            for member in (p or proof())["observed_member_ids"][row["values"]["period"]]
        ]
    return result


def test_matched_change_and_index_keep_labels_and_lineage(calc):
    s = grouped()
    original = deepcopy(s)
    result = calc.analyze(s, analyze_args())
    assert result["rows"][0]["values"]["percent_change"] == "50"
    assert any(d["code"] == "MATCHED_GROUP" and "24/27" in d["message"] for d in result["diagnostics"])
    assert "partial" in result["rows"][0]["cells"]["percent_change"]["cell_flags"]
    for row in s.table:
        for entry in s.row_lineage[row["row_id"]]:
            assert entry in result["row_lineage"]["s-1"]
    indexed = calc.execute([index()], {"s": s})
    assert values(indexed) == ["100", "150"]
    assert any(d["code"] == "MATCHED_GROUP" for d in indexed["diagnostics"])
    assert s == original


def test_mismatched_proof_refuses_partial_endpoints(calc):
    p = proof()
    p["definition_id"] = "other"
    s = grouped(p)
    assert calc.analyze(s, analyze_args())["refused"][0]["reason"] == "PARTIAL_ENDPOINT"
    with pytest.raises(CalculationError) as error:
        calc.execute([index()], {"s": s})
    assert error.value.code == "PARTIAL_ENDPOINT"


def test_unflagged_incomplete_group_still_gets_partial_flag(calc):
    s = grouped()
    for row in s.table:
        row["cells"]["value"]["cell_flags"] = []
    result = calc.analyze(s, analyze_args())
    assert "partial" in result["rows"][0]["cells"]["percent_change"]["cell_flags"]


def test_below_floor_is_refused_not_drawn_as_a_number(calc):
    s = grouped(proof(observed=1, expected=3))
    assert calc.analyze(s, analyze_args())["rows"] == []
    with pytest.raises(CalculationError):
        calc.execute([index()], {"s": s})


def test_group_coverage_is_member_coverage_at_display_floor(calc):
    result = calc.execute([index()], {"s": grouped(proof(observed=2, expected=3))})
    membership = [c for c in result["coverage"] if c["method"] == "count"]
    assert len(membership) == 1
    assert (membership[0]["observed"], membership[0]["expected"]) == (2, 3)
    assert membership[0]["missing_members"] == ["M02"]


def test_append_preserves_right_group_proof(calc):
    left = source([("B", "2010", "10"), ("B", "2023", "20")])
    right = grouped()
    # Give right rows their own immutable identities.
    right.table = [dict(r, row_id="r-" + r["row_id"]) for r in right.table]
    right.row_lineage = {"r-" + k: v for k, v in right.row_lineage.items()}
    result = calc.execute([append(), index()], {"s": left, "r": right})
    assert any(d["code"] == "MATCHED_GROUP" for d in result["diagnostics"])


def test_malformed_proof_refuses_without_exception_leak(calc):
    s = grouped()
    s.group_proofs['{"geo":"A"}'] = []
    assert calc.analyze(s, analyze_args())["refused"][0]["reason"] == "PARTIAL_ENDPOINT"


@pytest.mark.parametrize("observed", [1, 2])
def test_u22_direct_display_is_gap_or_labelled_partial(calc, observed):
    s = grouped(proof(observed=observed, expected=3))
    result = calc.execute([], {"s": s})
    if observed == 1:
        assert values(result, "value") == [None, None]
        assert {r["cells"]["value"]["missing_reason"] for r in result["table"]} == {"below_coverage_floor"}
        assert calc.summary(s, from_period="2010", to_period="2023")["series"][0]["first"]["cell"]["value"] is None
    else:
        assert values(result, "value") == ["20", "30"]
        assert any(d["code"] == "MATCHED_GROUP" for d in result["diagnostics"])
