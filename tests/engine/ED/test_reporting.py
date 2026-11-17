"""Synthetic receipts cannot close real measurement or release gates."""

import json
from pathlib import Path

import pytest

from railway_engine.evaluation.documents import reporting
from railway_engine.evaluation.documents.metrics import count


@pytest.fixture
def run(tmp_path):
    slots = ["DE1", "DE2", "HU1", "HU2", "EN1", "EN2", "SC1", "CH1", "WEB1", "WEB2"]
    pages = [
        {
            "slot": s,
            "page_id": s,
            "language": "de"
            if s.startswith("DE")
            else "hu"
            if s.startswith("HU")
            else "en",
            "page_kind": "table",
            "media_type": "application/warc"
            if s.startswith("WEB")
            else "application/pdf",
        }
        for s in slots
    ]
    coverage = {
        "target": 10,
        "pages": pages,
        "confirmed_slots": slots,
        "numeric_question_ids": ["n"],
        "passage_question_ids": ["p"],
        "synthetic": False,
    }
    manifest = {
        "pages": [
            {
                "gold": {
                    "page_id": p["page_id"],
                    "language": p["language"],
                    "page_kind": p["page_kind"],
                }
            }
            for p in pages
        ]
    }
    rows = [
        {
            "page_id": p["page_id"],
            "language": p["language"],
            "page_kind": p["page_kind"],
            "reader": r,
            "failure": None,
            "status": "accepted",
            "metrics": {"cell_exact": count(1, 2), "quote_location": count(0, 0)},
        }
        for p in pages
        if p["media_type"] == "application/pdf"
        for r in ["text_layer", "structural"]
    ]
    gate = {
        "input_status": "valid",
        "answer_path_qualified": True,
        "publication": {
            "artifact_sha": "a" * 64,
            "terminal_verified": True,
            "run_id": "00000000-0000-0000-0000-000000000001",
        },
    }
    for name, data in [
        ("manifest.json", manifest),
        ("metrics.json", rows),
        ("gate.json", gate),
        (
            "retrieval.json",
            {
                "questions": [
                    {
                        "id": "n",
                        "qualified": True,
                        "keyword": True,
                        "vector": True,
                        "merged": True,
                    }
                ]
            },
        ),
    ]:
        (tmp_path / name).write_text(json.dumps(data))
    native = [
        {
            "page_id": s,
            "attempted": True,
            "located": True,
            "geometry_metrics": "unsupported",
        }
        for s in ["WEB1", "WEB2"]
    ]
    prose = {
        "questions": [
            {
                "id": "p",
                "qualified": True,
                "keyword": True,
                "vector": True,
                "merged": True,
            }
        ]
    }
    return (
        tmp_path,
        coverage,
        native,
        {"attempted": True, "strength": "ocr_read"},
        prose,
    )


def test_complete_measurement_and_release_are_separate(run):
    path, coverage, native, ocr, prose = run
    result = reporting.summarize(path, coverage, native, ocr, prose)
    assert result["measurement_complete"] and result["release_qualified"]
    assert result["attempted_pairs"] == result["completed_pairs"] == 8
    assert result["by_reader"]["structural"]["cell_exact"] == count(8, 16)
    assert result["by_reader"]["structural"]["quote_location"] == count(0, 0)
    assert result["by_reader_language"]["structural"]["de"]["cell_exact"] == count(2, 4)
    prose["questions"][0]["vector"] = False
    assert not reporting.summarize(path, coverage, native, ocr, prose)[
        "release_qualified"
    ]


def test_snippet_receipt_separates_readers_languages_and_native_controls(run):
    path, coverage, native, ocr, prose = run
    coverage["measurement_mode"] = "railway-snippets/1"
    rows = json.loads((path / "metrics.json").read_text())
    for row in rows:
        row["metrics"] = {"snippets_found": count(1 if row["reader"] == "structural" else 0, 2)}
    (path / "metrics.json").write_text(json.dumps(rows))
    result = reporting.summarize(path, coverage, native, ocr, prose)
    assert not result["release_qualified"]
    assert result["complete_tables"] == "not measured"
    assert result["by_reader_language"]["structural"]["de"]["snippets_found"] == count(2, 4)
    assert result["by_reader_language"]["text_layer"]["de"]["snippets_found"] == count(0, 4)
    assert result["native_control_denominator"] == count(2, 2)


def test_failed_readers_still_count_attempts_not_completed_pairs(run):
    path, coverage, native, ocr, prose = run
    rows = json.loads((path / "metrics.json").read_text())
    rows[0]["failure"] = "TimeoutError"
    rows[0]["status"] = "failed"
    (path / "metrics.json").write_text(json.dumps(rows))
    result = reporting.summarize(path, coverage, native, ocr, prose)
    assert result["attempted_pairs"] == 8 and result["completed_pairs"] == 7
    assert result["measurement_complete"]


@pytest.mark.parametrize(
    "change",
    [
        "missing_slot",
        "native",
        "terminal",
        "omitted_question",
        "synthetic",
        "duplicate_row",
    ],
)
def test_incomplete_or_synthetic_never_closes_the_real_gate(run, change):
    path, coverage, native, ocr, prose = run
    if change == "missing_slot":
        coverage["confirmed_slots"].pop()
    if change == "native":
        native.pop()
    if change == "terminal":
        gate = json.loads((path / "gate.json").read_text())
        gate["publication"]["terminal_verified"] = False
        (path / "gate.json").write_text(json.dumps(gate))
    if change == "omitted_question":
        prose["questions"] = []
    if change == "synthetic":
        coverage["synthetic"] = True
    if change == "duplicate_row":
        rows = json.loads((path / "metrics.json").read_text())
        rows.append(rows[0])
        (path / "metrics.json").write_text(json.dumps(rows))
    result = reporting.summarize(path, coverage, native, ocr, prose)
    assert not result["release_qualified"]
    if change != "omitted_question":
        assert not result["measurement_complete"]


def test_empty_support_never_reports_success(tmp_path):
    result = reporting.summarize(tmp_path, {}, [], {}, {})
    assert not result["measurement_complete"] and not result["release_qualified"]
    assert result["confirmed"] == count(0, 10)


def test_native_control_locates_exact_human_quotes_and_retains_failures(tmp_path):
    import hashlib
    import io

    from warcio.statusandheaders import StatusAndHeaders
    from warcio.warcwriter import WARCWriter

    stream = io.BytesIO()
    writer = WARCWriter(stream, gzip=False)
    url = "https://example.invalid/article"
    writer.write_record(
        writer.create_warc_record(
            url,
            "response",
            payload=io.BytesIO(
                b"<html><body><p>Railway opens in 2025.</p></body></html>"
            ),
            http_headers=StatusAndHeaders(
                "200 OK", [("Content-Type", "text/html")], protocol="HTTP/1.1"
            ),
        )
    )
    data = stream.getvalue()
    path = tmp_path / "article.warc"
    path.write_bytes(data)
    entry = {
        "source_path": str(path),
        "source_url": url,
        "gold": {
            "page_id": "WEB1",
            "artifact_sha256": hashlib.sha256(data).hexdigest(),
            "regions": [{"id": "q", "text": "opens in 2025."}],
        },
        "required_quote_region_ids": ["q"],
    }
    assert reporting.native_control(entry)["located"]
    entry["gold"]["regions"][0]["bbox_norm"] = [0, 0, 1, 1]
    sampled = reporting.native_control(entry, sampled=True)
    assert sampled["metrics"]["snippets_found"] == count(1, 1)
    assert sampled["quote_locations"] == "not measured"
    entry["gold"]["regions"][0]["text"] = "opens in 2024."
    result = reporting.native_control(entry)
    assert result["attempted"] and not result["located"]
    assert result["geometry_metrics"] == "unsupported"


def test_system_driver_writes_a_blocked_receipt_without_human_returns(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "qualification_system", Path(__file__).with_name("qualification_system.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    code = module.run(
        {"selection_path": str(tmp_path / "absent.json")}, tmp_path / "run"
    )
    result = json.loads((tmp_path / "run/receipt.json").read_text())
    assert (
        code == 3
        and not result["measurement_complete"]
        and not result["release_qualified"]
    )
    assert result["status"] == "blocked"
