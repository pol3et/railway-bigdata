from copy import deepcopy
import pytest


def page():
    cell = dict(
        table_id="t",
        r=1,
        c=1,
        bbox_norm=[0.1, 0.1, 0.4, 0.2],
        text="12",
        value_num="12",
        unit="EUR",
        row_header=["Rail"],
        col_header=["2025 EUR"],
        year=2025,
        year_required=True,
    )
    return dict(
        page_id="p",
        language="de",
        page_kind="table",
        cells=[cell],
        regions=[
            dict(
                id="b",
                kind="text",
                block_kind="paragraph",
                bbox_norm=[0, 0, 1, 1],
                text="Rail 12 EUR 2025 für",
            )
        ],
        reading_order=["b"],
    )


def prediction():
    p = deepcopy(page())
    p["cells"][0].update(strength="text_layer_verified", flags=[])
    p.update(status="accepted", retention="original_bytes", elapsed_s=0.1)
    return p


def test_metric_denominators_and_empty_support():
    from railway_engine.evaluation.documents.metrics import score_page

    good = score_page(page(), prediction())
    assert good["cell_exact"] == dict(numerator=1, denominator=1, value=1.0)
    assert good["numeric_recall"]["value"] == 1
    empty = score_page(
        dict(cells=[], regions=[], reading_order=[]), dict(cells=[], regions=[])
    )
    assert empty["cell_exact"]["value"] is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("value_num", "-12"),
        ("unit", "HUF"),
        ("year", 2024),
        ("row_header", ["Other"]),
        ("flags", ["unit_unknown"]),
    ],
)
def test_mutations_fail_required_fact_qualification(field, value):
    from railway_engine.evaluation.documents.metrics import score_page

    candidate = prediction()
    candidate["cells"][0][field] = value
    result = score_page(page(), candidate)
    assert result["usable_cells"]["numerator"] == 0
    assert result["usable_tables"] == []


def test_missing_spurious_spanning_count_and_unflagged_error():
    from railway_engine.evaluation.documents.metrics import score_page

    p = prediction()
    p["cells"][0]["value_num"] = "99"
    p["cells"].append(dict(p["cells"][0], bbox_norm=[0.6, 0.6, 0.7, 0.7], c=9))
    m = score_page(page(), p)
    assert m["cell_exact"]["denominator"] == 2
    assert m["unflagged_errors"] == 2
    assert (
        score_page(page(), dict(cells=[], regions=[]))["cell_exact"]["denominator"] == 1
    )


def test_gold_missing_associations_cannot_qualify():
    from railway_engine.evaluation.documents.metrics import score_page

    gold = page()
    del gold["cells"][0]["year_required"]
    assert score_page(gold, prediction())["usable_cells"]["numerator"] == 0


def test_reader_decision_rule_predeclared():
    from railway_engine.evaluation.documents.metrics import recommend

    assert recommend([]) == "insufficient_support"
    assert (
        recommend(
            [
                dict(
                    text_layer=dict(
                        numeric_missing=0, order_distance=3, cell_correct=0
                    ),
                    structural=dict(
                        numeric_missing=1, order_distance=1, cell_correct=1
                    ),
                )
            ]
        )
        == "structural"
    )
    assert (
        recommend(
            [
                dict(
                    text_layer=dict(
                        numeric_missing=0, order_distance=3, cell_correct=0
                    ),
                    structural=dict(
                        numeric_missing=2, order_distance=1, cell_correct=1
                    ),
                )
            ]
        )
        == "hybrid"
    )
