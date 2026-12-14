"""Explicit model-free Docling native options, independent of PDF layout assets."""

from importlib.metadata import version
from importlib import import_module
from io import BytesIO

from .admission import MAX_BYTES, MAX_ENTRIES, MAX_MEMBER, MAX_UNPACKED, admit

BACKENDS = {
    "DOCX": ("msword_backend", "MsWordDocumentBackend"),
    "XLSX": ("msexcel_backend", "MsExcelDocumentBackend"),
    "PPTX": ("mspowerpoint_backend", "MsPowerpointDocumentBackend"),
    "ODT": ("opendocument_backend", "OdtDocumentBackend"),
    "ODS": ("opendocument_backend", "OdsDocumentBackend"),
    "ODP": ("opendocument_backend", "OdpDocumentBackend"),
    "HTML": ("html_backend", "HTMLDocumentBackend"),
    "MD": ("md_backend", "MarkdownDocumentBackend"),
    "CSV": ("csv_backend", "CsvDocumentBackend"),
    "EPUB": ("epub_backend", "EpubDocumentBackend"),
}


def format_option(spec):
    from docling.datamodel import backend_options as backends
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.pipeline_options import ConvertPipelineOptions
    from docling import document_converter as converters
    from docling.pipeline.simple_pipeline import SimplePipeline

    common = {"enable_remote_fetch": False, "enable_local_fetch": False}
    archive = dict(max_total_bytes=MAX_UNPACKED, max_file_bytes=MAX_MEMBER, max_member_count=MAX_ENTRIES)
    if spec.docling_format == "DOCX":
        options = backends.MsWordBackendOptions(**common, render_chart_images=False)
    elif spec.docling_format == "XLSX":
        options = backends.MsExcelBackendOptions(
            **common, **archive, parse_charts=False, render_chart_images=False,
        )
    elif spec.docling_format == "ODS":
        options = backends.OdsBackendOptions(**common)
    elif spec.docling_format == "HTML":
        options = backends.HTMLBackendOptions(**common, render_page=False, fetch_images=False)
    elif spec.docling_format == "MD":
        options = backends.MarkdownBackendOptions(**common, fetch_images=False, encoding="utf-8-sig")
    elif spec.docling_format == "CSV":
        options = backends.CsvBackendOptions(**common, encoding="utf-8-sig")
    elif spec.docling_format == "EPUB":
        options = backends.EpubBackendOptions(**common, **archive, fetch_images=False)
    else:
        options = backends.DeclarativeBackendOptions(**common)
    pipeline = ConvertPipelineOptions(
        document_timeout=60,
        accelerator_options=AcceleratorOptions(num_threads=1, device=AcceleratorDevice.CPU),
        enable_remote_services=False, allow_external_plugins=False,
        do_picture_classification=False, do_picture_description=False, do_chart_extraction=False,
    )
    module, name = BACKENDS[spec.docling_format]
    backend = getattr(import_module("docling.backend." + module), name)
    return getattr(converters, spec.option_class)(pipeline_cls=SimplePipeline, pipeline_options=pipeline,
                                                backend=backend, backend_options=options)


def convert_native(data, media_type):
    """Backend structure only. Original-bound source mapping/publication is separate."""
    spec = admit(data, media_type)
    from docling.datamodel.base_models import ConversionStatus, DocumentStream, InputFormat
    from docling.document_converter import DocumentConverter

    native_format = InputFormat[spec.docling_format]
    option = format_option(spec)
    converter = DocumentConverter(allowed_formats=[native_format], format_options={native_format: option})
    result = converter.convert(
        DocumentStream(name="stored." + spec.name, stream=BytesIO(data)),
        max_file_size=MAX_BYTES, raises_on_error=True,
    )
    if result.status != ConversionStatus.SUCCESS or result.document is None:
        raise ValueError("native_conversion_failed")
    return {
        "format": spec.name, "document": result.document.export_to_dict(),
        "pipeline": "SimplePipeline", "backend": option.backend.__name__,
        "reader_version": "docling/" + version("docling"), "model_calls": 0,
    }
