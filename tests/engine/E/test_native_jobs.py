"""Generic native processors reuse the existing closed job/publication ports."""
from uuid import uuid4

import pytest

from .conftest import BytesSource
from .test_native_admission import FIXTURES, inputs
from .test_native_preparation import native_handoff, structure_only


def test_native_parser_reads_only_the_requested_retained_artifact(handoff, policy):
    from railway_engine.documents.native.service import NativeParser
    fixture = inputs()[0]
    raw = (FIXTURES / fixture["path"]).read_bytes()
    request = native_handoff(fixture, handoff)
    class Reader:
        def read(self, data, media_type, deadline_s):
            assert data == raw and media_type == request["media_type"] and deadline_s <= 60
            return structure_only(data, media_type)
    parser = NativeParser(BytesSource(raw), request, run_id=str(uuid4()), reader=Reader())
    draft = parser.parse_structure(request["artifact_sha256"], dict(media_type=request["media_type"],
        language_hint=request["language_hint"], doc_type_hint=request["doc_type_hint"], page_range=None), policy)
    assert draft is parser.prepared.model and draft["pages"] == []
    assert parser.measurements["model_calls"] == 0
    with pytest.raises(ValueError, match="native_artifact_mismatch"):
        parser.parse_structure("0"*64, {}, policy)


def test_native_dispatch_uses_the_existing_job_before_pdf_services(handoff, monkeypatch):
    from contextlib import contextmanager
    from railway_engine.documents.parse.service import configured_service
    from railway_engine.documents.native import service as native
    fixture = inputs()[0]
    request = native_handoff(fixture, handoff)
    expected = object()
    @contextmanager
    def configured(ctx, payload):
        assert payload is request
        yield expected
    monkeypatch.setattr(native, "configured_native_service", configured)
    with configured_service(object(), request) as actual:
        assert actual is expected


def test_native_default_gate_refuses_before_connections_or_reader(handoff, monkeypatch):
    from railway_engine.documents.native.service import configured_native_service
    monkeypatch.delenv("RAIL_NATIVE_FORMATS_ENABLED", raising=False)
    with pytest.raises(ValueError, match="native routing is disabled"):
        with configured_native_service(object(), native_handoff(inputs()[0], handoff)):
            pytest.fail("native service escaped its default gate")
