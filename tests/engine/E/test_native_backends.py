"""Actual locked native backends, no PDF pipeline, models, rendering or network."""

import json
import socket

import pytest

from .test_native_admission import FIXTURES, inputs


@pytest.mark.parametrize("fixture", inputs(), ids=lambda row: row["format"])
def test_native_backend_keeps_authored_unicode_quote(fixture, monkeypatch):
    from railway_engine.documents.native.docling_reader import convert_native
    from docling.pipeline.standard_pdf_pipeline import StandardPdfPipeline

    def denied(*args, **kwargs):
        pytest.fail("native fixture attempted network or PDF layout pipeline")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket, "create_connection", denied)
    monkeypatch.setattr(StandardPdfPipeline, "__init__", denied)
    result = convert_native((FIXTURES / fixture["path"]).read_bytes(), fixture["media_type"])
    assert fixture["expected_quote"] in json.dumps(result["document"], ensure_ascii=False)
    assert result["pipeline"] == "SimplePipeline"
    assert result["model_calls"] == 0
    assert result["format"] == fixture["format"]


def test_native_options_are_explicit_and_offline():
    from railway_engine.documents.native.admission import FORMATS
    from railway_engine.documents.native.docling_reader import format_option

    for spec in FORMATS:
        option = format_option(spec)
        assert option.pipeline_cls.__name__ == "SimplePipeline"
        assert not option.pipeline_options.enable_remote_services
        assert not option.pipeline_options.allow_external_plugins
        assert not option.pipeline_options.do_picture_classification
        assert not option.pipeline_options.do_picture_description
        assert not option.pipeline_options.do_chart_extraction
        assert not option.backend_options.enable_remote_fetch
        assert not option.backend_options.enable_local_fetch
        assert not getattr(option.backend_options, "render_page", False)
        assert not getattr(option.backend_options, "fetch_images", False)
