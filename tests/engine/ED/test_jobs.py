from time import monotonic
import pytest


def test_no_labels_not_qualified_and_readers_separate():
    from railway_engine.evaluation.documents.runner import compare

    result = compare(
        dict(
            pages=[],
            target=10,
            release_reader="structural",
            required_languages=["de", "hu", "en"],
            questions=[],
        ),
        {},
        deadline=monotonic() + 1,
        cancel=lambda: False,
    )
    assert not result["answer_path_qualified"]
    assert not result["comparison_executed"]
    assert result["labelled"] == 0 and result["target"] == 10


def test_cancel_and_deadline_before_work():
    from railway_engine.evaluation.documents.runner import compare

    with pytest.raises(InterruptedError):
        compare({}, {}, deadline=monotonic() + 1, cancel=lambda: True)
    with pytest.raises(TimeoutError):
        compare({}, {}, deadline=monotonic() - 1, cancel=lambda: False)


def test_invalid_cli_still_writes_gate(tmp_path):
    import json
    from railway_engine.evaluation.documents.cli import main

    path = tmp_path / "manifest.json"
    path.write_text("{}")
    assert (
        main(
            [
                "run",
                "--manifest",
                str(path),
                "--readers",
                "text_layer,structural",
                "--out",
                str(tmp_path / "result"),
            ]
        )
        == 3
    )
    gate = json.loads((tmp_path / "result/gate.json").read_text())
    assert not gate["answer_path_qualified"] and gate["input_status"] == "invalid"
    assert gate["target"] == 10 and gate["eligible"] == 8 and gate["paired"] == 0
    for name in [
        "manifest.json",
        "reader-cells.jsonl",
        "metrics.json",
        "retrieval.json",
        "report.md",
        "spend.json",
        "permissions.json",
    ]:
        assert (tmp_path / "result" / name).exists()


def test_measurement_grid_keeps_missing_and_spurious_predictions(make_draft):
    from railway_engine.evaluation.documents.jobs import measurement_grid

    draft = make_draft([["Rail", "2025 EUR"], ["West", "12"]])
    gold = dict(
        page_no=1,
        cells=[dict(table_id="gold", r=1, c=1, bbox_norm=[0.7, 0.7, 0.8, 0.8])],
    )
    prediction = dict(draft=draft, normalized=dict(tables=draft["tables"]), cells=[])
    model, normalized = measurement_grid(prediction, gold)
    assert model["tables"][0]["table_id"] == "measurement:gold"
    assert normalized["cells"][0]["value_num"] is None
    assert normalized["cells"][0]["text_raw"] == ""
    assert "missing_prediction" in normalized["cells"][0]["flags"]
    assert (
        len(normalized["cells"]) == 5
    )  # one missing gold slot plus four unmatched native cells


def test_native_controls_are_not_completed_pdf_pairs(tmp_path):
    import hashlib
    from railway_engine.evaluation.documents.runner import compare

    path = tmp_path / "page.html"
    path.write_bytes(b"<p>Native control</p>")
    gold = dict(
        page_id="web",
        page_no=1,
        language="de",
        page_kind="text",
        artifact_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        human_confirmed=True,
        confirmed_by="human-fixture",
        confirmed_at="2026-11-16T00:00:00Z",
        cells=[],
        regions=[],
        reading_order=[],
    )
    manifest = dict(
        target=10,
        pages=[dict(gold=gold, source_path=str(path), media_type="text/html")],
    )
    report = compare(
        manifest,
        {"text_layer": object(), "structural": object()},
        deadline=monotonic() + 5,
        cancel=lambda: False,
    )
    assert report["paired"] == 0 and report["eligible"] == 8
    assert not report["comparison_executed"]


def test_protocol_quote_regions_reach_location_metric(tmp_path):
    import hashlib
    from railway_engine.evaluation.documents.runner import compare

    path = tmp_path / "fixture.pdf"
    path.write_bytes(b"synthetic reader fixture")
    region = dict(
        id="quote-1",
        kind="text",
        block_kind="paragraph",
        text="Required words",
        bbox_norm=[0, 0, 0.5, 0.5],
    )
    gold = dict(
        page_id="p",
        page_no=1,
        language="en",
        page_kind="text",
        artifact_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        human_confirmed=True,
        confirmed_by="fixture",
        confirmed_at="2026-11-16T00:00:00Z",
        cells=[],
        regions=[region],
        reading_order=["quote-1"],
    )

    class Reader:
        revision = "fixture/1"

        def read(self, data, page, *, deadline):
            return dict(
                cells=[],
                regions=[dict(region, bbox_norm=[0.5, 0.5, 1, 1])],
                status="accepted",
            )

    result = compare(
        dict(
            pages=[
                dict(
                    gold=gold,
                    source_path=str(path),
                    required_quote_region_ids=["quote-1"],
                )
            ]
        ),
        {"structural": Reader()},
        deadline=monotonic() + 1,
        cancel=lambda: False,
    )
    assert result["rows"][0]["metrics"]["quote_location"] == dict(
        numerator=0, denominator=1, value=0
    )
