"""Unpaginated original passages through F's existing closed read projections."""
import pytest

from .test_native_admission import inputs
from .test_native_publication_rows import prepared_rows


@pytest.mark.parametrize("fixture", inputs(), ids=lambda row: row["format"])
def test_native_passages_preserve_evidence_in_search_and_exact_reads(fixture, handoff):
    from railway_engine.documents.native.publication import publication_rows
    from railway_engine.documents.native.sources import replay_many
    from railway_engine.documents.search import chunk_passages, project_hit, project_passage

    data, prepared, context, result = prepared_rows(fixture, handoff)
    rows = publication_rows(prepared, data, context, result, source_map_sha="b" * 64,
                            doc_type="report", policy={}, existing_document=None, lookup_evidence=lambda key: None)
    evidence = {e["id"]: e for e in rows["evidence"]}
    passages = [dict(p, reading_id=result["parse_run_id"], selector=evidence[p["evidence_id"]]["selector"],
                     title="Synthetic native fixture") for p in rows["passages"]]
    chunks = chunk_passages(passages)
    assert chunks and {link["passage_id"] for c in chunks for link in c["links"]} == {p["id"] for p in passages}
    for passage in passages:
        hit = project_hit(passage, "builtin")
        window = project_passage(passage, 0, 1500)
        proof = evidence[passage["evidence_id"]]
        assert hit["page"] is None and hit["bbox_norm"] is None
        assert window["page"] is None and window["locator"]["page_size_pt"] is None
        assert window["locator"]["boxes_pt"] == window["locator"]["boxes_norm"] == []
        assert window["evidence_id"] == hit["evidence_id"] == proof["id"]
        assert window["locator"]["selector"] == proof["selector"]
        original = replay_many(data, [proof["original_locator"]["native"]])[0]
        assert window["text"] == original[window["start"]:window["end"]]
        assert window["untrusted"] is True
        assert window["retention"] == handoff["retention"] and window["display"] == handoff["display"]
