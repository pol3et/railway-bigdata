"""A default-off format gate preserves the installed acquisition continuations."""
import pytest

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def test_native_media_and_dispatch_require_trusted_opt_in(monkeypatch):
    from railway_engine.acquisition.gateway.gateway import accepted_media
    from railway_engine.acquisition.gateway.handoff import document_processors
    monkeypatch.delenv("RAIL_NATIVE_FORMATS_ENABLED", raising=False)
    assert DOCX not in accepted_media("synthetic", "https://public.example/report")
    assert document_processors(DOCX, "manual") == []
    monkeypatch.setenv("RAIL_NATIVE_FORMATS_ENABLED", "1")
    assert DOCX in accepted_media("synthetic", "https://public.example/report")
    assert document_processors(DOCX, "manual") == ["doc.parse@1"]
    assert document_processors(DOCX, "on_request") == ["doc.parse_on_request@1"]
    assert document_processors("application/octet-stream", "manual") == []


@pytest.mark.parametrize("enabled", ["0", "1"])
def test_pdf_and_saved_news_keep_their_existing_processors(enabled, monkeypatch):
    from railway_engine.acquisition.gateway.handoff import document_processors
    monkeypatch.setenv("RAIL_NATIVE_FORMATS_ENABLED", enabled)
    assert document_processors("application/pdf", "manual") == ["doc.page_images@1", "doc.parse@1"]
    assert document_processors("application/pdf", "on_request") == ["doc.page_images@1", "doc.parse_on_request@1"]
    assert document_processors("application/warc", "manual") == ["doc.parse@1"]


@pytest.mark.parametrize("media_type",["application/pdf","application/warc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"])
def test_browser_fetch_keeps_its_closed_v2_parser_graph(media_type,monkeypatch):
    from railway_engine.acquisition.gateway.handoff import document_processors
    monkeypatch.setenv("RAIL_NATIVE_FORMATS_ENABLED","1")
    actual=document_processors(media_type,"on_request",fetch_processor="acq.fetch@2")
    assert actual==(["doc.page_images@1"] if media_type=="application/pdf" else [])+["doc.parse_on_request@2"]
