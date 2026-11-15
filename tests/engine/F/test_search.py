"""Failure modes: lost provenance, broken tables, leakage and unstable ranks."""

from uuid import UUID

import pytest


def passage(number=1, text="Railway costs", **changes):
    value = {
        "id": str(UUID(int=number)),
        "reading_id": str(UUID(int=100)),
        "document_id": str(UUID(int=200)),
        "ordinal": number,
        "kind": "paragraph",
        "text": text,
        "heading_path": ["Audit", "Costs"],
        "language": "de",
        "strength": "text_layer_verified",
        "flags": [],
        "display": "full",
        "retention": "original_bytes",
        "evidence_id": str(UUID(int=300 + number)),
        "page_no": 1,
        "bbox": [10, 20, 100, 40],
        "bbox_norm": [0.1, 0.2, 1, 0.4],
        "width_pt": 100,
        "height_pt": 100,
        "page_status": "accepted",
        "selector": {
            "selector_type": "pdf_region",
            "page": 1,
            "bbox": [10, 20, 100, 40],
            "bbox_norm": [0.1, 0.2, 1, 0.4],
        },
        "title": "Synthetic audit",
        "issuer_label": "Test publisher",
        "issued_date": None,
        "source_url": "https://example.invalid/a.pdf",
    }
    value.update(changes)
    return value


def test_chunk_links_multiple_passages():
    from railway_engine.documents.search import chunk_passages

    inputs = [passage(1, "First words."), passage(2, "Őr 🚆 second words.")]
    chunks = chunk_passages(inputs)
    assert len(chunks) == 1
    assert [x["passage_id"] for x in chunks[0]["links"]] == [x["id"] for x in inputs]
    for p, link in zip(inputs, chunks[0]["links"], strict=True):
        assert (
            chunks[0]["search_text"][link["char_start"] : link["char_end"]] == p["text"]
        )


def test_table_not_split_without_headers():
    from railway_engine.documents.search import chunk_passages

    p = passage(kind="table")
    cells = [
        {
            "r": r,
            "c": c,
            "text_raw": str(r) if c == 0 else f"{r}.25",
            "row_header": [f"Year {r}"],
            "col_header": ["Year" if c == 0 else "Cost"],
            "unit": "EUR",
        }
        for r in range(65)
        for c in range(2)
    ]
    chunks = chunk_passages([p], tables={p["id"]: {"title": "Budget", "cells": cells}})
    assert len(chunks) == 2
    assert all(
        "Budget" in c["search_text"] and "Cost" in c["search_text"] for c in chunks
    )
    assert all(c["links"][0]["passage_id"] == p["id"] for c in chunks)
    assert "64.25 EUR" in chunks[-1]["search_text"]


def test_heading_language_and_policy_boundaries():
    from railway_engine.documents.search import chunk_passages

    values = [
        passage(1),
        passage(2, heading_path=["Other"]),
        passage(3, language="hu"),
        passage(4, kind="page_footer"),
        passage(5, display="link_only"),
        passage(6, strength="generated"),
    ]
    chunks = chunk_passages(values)
    assert len(chunks) == 4
    assert {l["passage_id"] for c in chunks for l in c["links"]} == {
        values[i]["id"] for i in (0, 1, 2, 5)
    }
    assert "[generated figure description]" in chunks[-1]["search_text"]


def test_rrf_stable_order():
    from railway_engine.documents.search import reciprocal_rank_fusion

    assert reciprocal_rank_fusion(["b", "a"], ["a", "b"]) == ["a", "b"]
    assert reciprocal_rank_fusion(["b", "b", "a"], ["a", "b"]) == ["a", "b"]
    assert "tail" not in reciprocal_rank_fusion(
        [str(i) for i in range(50)] + ["tail"], []
    )


def test_read_passage_exact_codepoint_offsets():
    from railway_engine.documents.search import project_passage

    text = "ő 🚆 e\u0301\n" + "exact words " * 200
    result = project_passage(passage(text=text), offset=2, max_chars=128)
    assert result["text"] == text[2:130]
    assert (result["start"], result["end"], result["next_offset"]) == (2, 130, 130)
    assert result["locator"]["char_offsets"] == {"start": 2, "end": 130}
    assert result["untrusted"] is True
    assert project_passage(passage(text=text), len(text), 128)["text"] == ""
    with pytest.raises(ValueError, match="offset"):
        project_passage(passage(text=text), len(text) + 1, 128)


def test_display_policy_in_search_and_read():
    from railway_engine.documents.search import (
        SearchError,
        project_hit,
        project_passage,
    )

    p = passage(text="private source", display="link_only")
    assert project_hit(p, "builtin")["snippet"] == ""
    with pytest.raises(SearchError, match="TEXT_UNAVAILABLE"):
        project_passage(p, 0, 128)
    p.update(display="excerpt", text="cited passage " * 200)
    assert len(project_passage(p, 0, 1500)["text"]) == 1500
    assert len(project_hit(p, "builtin")["snippet"]) == 240
    p["strength"] = "generated"
    assert project_hit(p, "builtin")["snippet"] == ""
    with pytest.raises(SearchError, match="TEXT_UNAVAILABLE"):
        project_passage(p, 0, 128)


def test_builtin_fusion_guard():
    from railway_engine.documents.search import FusionGuard

    guard = FusionGuard.from_measurements(
        keyword_engine="builtin", vector_found=8, merged_found=7, total=10
    )
    assert guard.identifier_only is True
    assert guard.keyword_candidates(["semantic"], ["B0106-01"]) == ["B0106-01"]
    assert not FusionGuard.from_measurements(
        keyword_engine="builtin", vector_found=7, merged_found=8, total=10
    ).identifier_only
    assert not FusionGuard.from_measurements(
        keyword_engine="bm25", vector_found=8, merged_found=7, total=10
    ).identifier_only
    with pytest.raises(ValueError):
        FusionGuard.from_measurements(
            keyword_engine="builtin", vector_found=11, merged_found=7, total=10
        )


@pytest.mark.parametrize(
    "vector", [[0.0] * 1024, [float("nan")] * 1024, [1.0] * 10, [float("inf")] * 1024]
)
def test_invalid_vectors_refused(vector):
    from railway_engine.documents.search.embeddings import checked_vector

    with pytest.raises(ValueError):
        checked_vector(vector)
