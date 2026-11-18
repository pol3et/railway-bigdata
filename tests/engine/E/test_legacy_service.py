"""A normal parse adapter consumes retained conversion bytes, never Docker."""
from io import BytesIO

import pytest

from .test_legacy_preparation import control, structure_only


def setup_parser(extension="doc"):
    from railway_engine.documents.legacy.service import LegacyParser
    raw, conversion, handoff = control(extension)
    class Store:
        def open(self, sha, options):
            assert sha == handoff["artifact_sha256"] and options["purpose"] == "parse"
            return BytesIO(raw)
    calls = []
    class Reader:
        def read(self, data, mime, deadline):
            calls.append((data, mime, deadline))
            return structure_only(data, mime)
    parser = LegacyParser(Store(), handoff, conversion, run_id="11111111-1111-4111-8111-111111111111",
                          accepted_images={conversion.receipt["image_digest"]}, reader=Reader())
    hints = dict(media_type=handoff["media_type"], language_hint=handoff["language_hint"],
                 doc_type_hint=handoff["doc_type_hint"], page_range=None)
    policy = dict(mode="batch", max_rung="R1", vision_token_budget=0, deadline_s=120)
    return parser, raw, conversion, handoff, hints, policy, calls


@pytest.mark.parametrize("extension", ["doc", "xls", "ppt"])
def test_legacy_adapter_reads_only_retained_conversion_and_keeps_recipe(extension):
    from railway_engine.documents.legacy.service import normalize_legacy
    parser, raw, conversion, handoff, hints, policy, calls = setup_parser(extension)
    model = parser.parse_structure(handoff["artifact_sha256"], hints, policy)
    assert calls == [(conversion.converted, conversion.receipt["converted_media_type"], 60)]
    assert model["document_key"] == handoff["artifact_sha256"] and model["pages"] == []
    recipe = parser.recipe_settings["legacy"]
    assert recipe["converted_sha256"] == conversion.receipt["converted_sha256"]
    assert recipe["original_sha256"] == handoff["artifact_sha256"]
    assert recipe["image_digest"] == conversion.receipt["image_digest"]
    assert parser.measurements["model_calls"] == 0
    normalized = normalize_legacy(parser.prepared)
    assert normalized["tables"] == model["tables"] and normalized["evidence_selectors"] == []
    assert all(c["value_num"] is None for c in normalized["cells"])
    repeated = parser.parse_structure(handoff["artifact_sha256"], hints, policy)
    # A fresh parse draft has a new draft ID and processing timestamps. Retained
    # conversion/source content and the recipe are stable; the publisher owns
    # the persisted reading/result identity and its duplicate suppression.
    assert all(repeated[key] == model[key] for key in ("document_key", "source", "blocks", "tables"))
    assert parser.recipe_settings["legacy"] == recipe
    assert len(calls) == 2  # Native rereading is allowed; conversion is never invoked.


@pytest.mark.parametrize("case", ["artifact", "hints", "pages", "model_budget"])
def test_legacy_adapter_refuses_before_native_read(case):
    parser, raw, conversion, handoff, hints, policy, calls = setup_parser()
    sha = handoff["artifact_sha256"]
    if case == "artifact": sha = "a" * 64
    elif case == "hints": hints["language_hint"] = "hu"
    elif case == "pages": hints["page_range"] = [1]
    else: policy["vision_token_budget"] = 1
    with pytest.raises(ValueError, match="legacy_"):
        parser.parse_structure(sha, hints, policy)
    assert calls == []


def test_legacy_adapter_uses_pdf_transcription_for_a_retained_fallback():
    from railway_engine.documents.legacy.service import LegacyParser,normalize_legacy
    from .legacy_pdf_controls import v2_control,_extract_pdf_text
    original,conversion,handoff=v2_control()
    class Store:
        def open(self,sha,options):return BytesIO(original)
    class Forbidden:
        def read(self,*args):raise AssertionError("fallback job must not retry native reading or conversion")
    calls=[]
    def pdf_reader(data):
        assert data==conversion.converted
        calls.append(data)
        return _extract_pdf_text(data)
    parser=LegacyParser(Store(),handoff,conversion,run_id="11111111-1111-4111-8111-111111111111",
        accepted_images={conversion.receipt["image_digest"]},reader=Forbidden(),pdf_reader=pdf_reader)
    draft=parser.parse_structure(handoff["artifact_sha256"],dict(media_type=handoff["media_type"],
        language_hint=handoff["language_hint"],doc_type_hint=handoff["doc_type_hint"],page_range=None),
        dict(mode="batch",max_rung="R1",vision_token_budget=0,deadline_s=60))
    assert len(calls)==1 and draft["parse"]["pipeline_version"]=="document-legacy-pdf/1"
    assert draft["pages"]==[] and normalize_legacy(parser.prepared)["cells"]==[]
    assert "pdf_fallback.py" in parser.recipe_settings["legacy"]["code"]
