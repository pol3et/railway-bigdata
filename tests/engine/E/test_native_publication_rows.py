"""Pure publication payload checks; database acceptance is a separate gate."""

from copy import deepcopy
from dataclasses import replace
import hashlib
from uuid import uuid4

import pytest

from .test_native_admission import FIXTURES, inputs
from .test_native_preparation import native_handoff, structure_only


def prepared_rows(fixture, handoff):
    from railway_engine.documents.native.preparation import prepare_native
    from railway_engine.documents.news.preparation import parse_result
    from railway_engine.documents.parse.publication import canonical_json

    data = (FIXTURES / fixture["path"]).read_bytes()
    prepared = prepare_native(data, native_handoff(fixture, handoff), str(uuid4()), reader=structure_only)
    reading = prepared.model["parse"]["parse_run_id"]
    context = dict(edition_id=str(uuid4()), processor_key="doc.native_parse@1", processor_version="1",
                   config_digest="e" * 64, role="primary", context=handoff["context"])
    result = parse_result(prepared.model, hashlib.sha256(canonical_json(prepared.model)).hexdigest(), 0.0)
    return data, prepared, context, result


@pytest.mark.parametrize("fixture", inputs(), ids=lambda row: row["format"])
def test_native_rows_preserve_original_locations_and_policy(fixture, handoff):
    from railway_engine.documents.native.publication import publication_rows
    from railway_engine.documents.native.sources import replay_many
    from railway_engine.documents.parse.contracts import validate

    data, prepared, context, result = prepared_rows(fixture, handoff)
    rows = publication_rows(prepared, data, context, result, source_map_sha="b" * 64,
                            doc_type="report", policy={}, existing_document=None, lookup_evidence=lambda key:None)
    assert rows["pages"] == [] and rows["table_cells"] == []
    assert rows["parse_runs"][0]["reader_plan"]["native"]["source_map_sha"] == "b" * 64
    assert len(rows["passages"]) == len(prepared.model["blocks"])
    assert rows["documents"][0]["retention"] == handoff["retention"]
    assert rows["documents"][0]["display"] == handoff["display"]
    assert rows["documents"][0]["rights_case"] == handoff["rights_case"]
    evidence = {r["id"]:r for r in rows["evidence"]}
    for row in evidence.values():
        validate("locator", row["selector"])
        assert row["selector_digest"]
        assert row["original_locator"]["source_map_sha"] == "b" * 64
    locations = [evidence[p["evidence_id"]]["original_locator"]["native"] for p in rows["passages"]]
    assert replay_many(data, locations) == [p["text"] for p in rows["passages"]]
    assert all(p["page_no"] is None and p["bbox"] is None for p in rows["passages"])


def test_existing_rows_are_reused_and_policy_mismatch_is_refused(handoff):
    from railway_engine.documents.native.publication import publication_rows

    data, prepared, context, result = prepared_rows(inputs()[0], handoff)
    options = dict(source_map_sha="b" * 64, doc_type="report", policy={},
                    existing_document=None, lookup_evidence=lambda key:None)
    first = publication_rows(prepared, data, context, result, **options)
    by_digest = {r["selector_digest"]:r for r in first["evidence"]}
    options.update(existing_document=first["documents"][0], lookup_evidence=by_digest.get)
    second = publication_rows(prepared, data, context, result, **options)
    assert second["documents"] == [] and second["evidence"] == []
    assert second["passages"] == first["passages"]
    changed = deepcopy(first["documents"][0])
    changed["display"] = "link_only"
    options["existing_document"] = changed
    with pytest.raises(ValueError, match="native_document_policy_mismatch"):
        publication_rows(prepared, data, context, result, **options)


@pytest.mark.parametrize("change", ["text", "locator", "flags"])
def test_native_publication_refuses_mutated_draft(change, handoff):
    from railway_engine.documents.native.publication import publication_rows

    data, original, context, result = prepared_rows(inputs()[0], handoff)
    prepared = replace(original, model=deepcopy(original.model), source_map=deepcopy(original.source_map))
    if change == "text":
        prepared.model["blocks"][0]["text"] = "invented"
    elif change == "locator":
        prepared.source_map["blocks"]["b0"]["path"] = "/invented"
    else:
        prepared.model["blocks"][0]["flags"] = ["instruction_like"]
    with pytest.raises(ValueError, match="native_.*mismatch"):
        publication_rows(prepared, data, context, result, source_map_sha="b" * 64,
                         doc_type="report", policy={}, existing_document=None, lookup_evidence=lambda key:None)


def test_native_table_text_cannot_differ_from_its_original_cell(handoff):
    from railway_engine.documents.native.publication import publication_rows

    fixture = next(f for f in inputs() if f["format"] == "xlsx")
    data, original, context, result = prepared_rows(fixture, handoff)
    prepared = replace(original, model=deepcopy(original.model))
    prepared.model["tables"][0]["cells"][0]["text_raw"] = "invented"
    with pytest.raises(ValueError, match="native_cell_content_mismatch"):
        publication_rows(prepared, data, context, result, source_map_sha="b" * 64,
                         doc_type="report", policy={}, existing_document=None, lookup_evidence=lambda key:None)


def test_native_adapter_forwards_current_lineage_arguments(monkeypatch, handoff):
    from railway_engine.documents.native.publication import NativePublisher, native_input_manifest
    from railway_engine.documents.parse.publication import DocumentPublisher
    from railway_engine.documents.publication.lineage import input_manifest, input_entry

    expected = object()
    data, prepared, context, result = prepared_rows(inputs()[0], handoff)
    body = input_manifest([input_entry(prepared.model["document_key"], "data", "sha256:" + prepared.model["document_key"])],
                          processor_key=context["processor_key"], processor_version="1", code_path=__file__,
                          settings={}, pages=[], models=[], parents=[])
    update = {"families":["passages", "tables"], "pages":None, "expected_manifest_sha":None}
    def publish(self, draft, images, normalized, context, *, input_manifest, family_update):
        assert input_manifest == native_input_manifest(body, prepared)
        assert family_update == update
        return expected
    monkeypatch.setattr(DocumentPublisher, "publish_document", publish)
    monkeypatch.setattr(NativePublisher, "_capture_policy", lambda *args:None)
    monkeypatch.setattr(NativePublisher, "_store_sidecars", lambda *args:None)
    publisher = NativePublisher(None, None, prepared)
    assert publisher.publish_document(prepared.model, {}, {}, context, input_manifest=body,
                                       family_update=update) is expected


def test_native_lineage_retains_projection_and_source_map(handoff):
    from railway_engine.documents.native.publication import native_input_manifest
    from railway_engine.documents.publication.lineage import input_manifest, input_entry
    from railway_engine.documents.parse.publication import canonical_json

    data, prepared, context, result = prepared_rows(inputs()[0], handoff)
    body = input_manifest([input_entry(prepared.model["document_key"], "data", "sha256:" + prepared.model["document_key"])],
                          processor_key=context["processor_key"], processor_version="1", code_path=__file__,
                          settings={}, pages=[], models=[], parents=[])
    enriched = native_input_manifest(body, prepared)
    expected = {hashlib.sha256(prepared.projection).hexdigest(),
                hashlib.sha256(canonical_json(prepared.source_map)).hexdigest()}
    assert {v["sha256"] for v in enriched["inputs"] if v["role"] == "attachment"} == expected
    assert body["inputs"] == enriched["inputs"][:1]
    assert len(body["inputs"]) == 1  # Caller recipe is unchanged.
    assert native_input_manifest(enriched, prepared) == enriched


def test_native_sidecars_require_the_publication_connection(handoff, monkeypatch):
    from railway_engine.documents.native.publication import NativePublisher

    data, prepared, context, result = prepared_rows(inputs()[0], handoff)
    writes = []
    class Storage:
        db = object()
        def put(self, stream, metadata):
            writes.append(metadata)
            return {"sha256": hashlib.sha256(stream.read()).hexdigest()}
    publisher = NativePublisher(object(), Storage(), prepared)
    monkeypatch.setattr(publisher, "_read", lambda *args: {"source_id":str(uuid4())})
    with pytest.raises(ValueError, match="native_storage_connection_mismatch"):
        publisher._store_sidecars(context)
    assert writes == []


@pytest.mark.parametrize("field,value", [("rowspan", 2), ("is_header", True), ("c", 4)])
def test_original_grid_attributes_cannot_be_reassigned(field, value, handoff):
    from railway_engine.documents.native.publication import publication_rows
    data, original, context, result = prepared_rows(inputs()[0], handoff)
    prepared = replace(original, model=deepcopy(original.model), source_map=deepcopy(original.source_map))
    cell = prepared.model["tables"][0]["cells"][-1]
    old_key = f"table:0:{cell['r']}:{cell['c']}"
    cell[field] = value
    new_key = f"table:0:{cell['r']}:{cell['c']}"
    prepared.source_map["cells"][new_key] = prepared.source_map["cells"].pop(old_key)
    with pytest.raises(ValueError, match="native_cell_content_mismatch"):
        publication_rows(prepared, data, context, result, source_map_sha="b" * 64,
                         doc_type="report", policy={}, existing_document=None, lookup_evidence=lambda key:None)


def test_normalized_native_cells_keep_original_evidence_and_no_geometry(handoff):
    from railway_engine.documents.native.publication import publication_rows
    from railway_engine.documents.native.tables import normalize_native
    fixture = next(f for f in inputs() if f["format"] == "csv")
    data, original, context, result = prepared_rows(fixture, handoff)
    normalized = normalize_native(original, data, dict(locale="en", publisher_family="unknown", symbol_policy_version="1"))
    model = deepcopy(original.model)
    model["tables"] = deepcopy(normalized["tables"])
    prepared = replace(original, model=model)
    rows = publication_rows(prepared, data, context, result, source_map_sha="b" * 64,
                            doc_type="report", policy={}, existing_document=None,
                            lookup_evidence=lambda key:None, normalized_tables=normalized)
    year = next(c for c in rows["table_cells"] if c["value_num"] == "2025")
    assert year["page_no"] is None and year["bbox"] is None and year["bbox_norm"] is None
    evidence = next(e for e in rows["evidence"] if e["id"] == year["evidence_id"])
    assert evidence["selector"]["selector_type"] == "csv_cell"
    assert evidence["quote_exact"] == "2025"
    assert evidence["original_locator"]["native_cell"]["cell"]["r"] == year["r"]
    assert year["strength"] == "text_layer_unchecked"  # No grounded row/year/unit context.
    prepared.model["tables"][0]["cells"][-1]["value_num"] = "9999"
    with pytest.raises(ValueError, match="native_normalization_mismatch"):
        publication_rows(prepared, data, context, result, source_map_sha="b" * 64,
                         doc_type="report", policy={}, existing_document=None,
                         lookup_evidence=lambda key:None, normalized_tables=deepcopy(normalized))
