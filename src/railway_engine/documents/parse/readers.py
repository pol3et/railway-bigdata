"""Offline Docling adapter. Inference runs in a bounded disposable process."""

import importlib.metadata
import io
import json
import os
import subprocess
import sys
from pathlib import Path


class ReaderUnavailable(RuntimeError):
    pass


class DoclingReader:
    def __init__(self, artifacts_path, *, memory_mb=4096):
        self.artifacts_path = (
            Path(artifacts_path).expanduser().resolve() if artifacts_path else None
        )
        if not self.artifacts_path or not self.artifacts_path.is_dir():
            raise ReaderUnavailable("Docling requires a local model directory")
        if not any(self.artifacts_path.rglob("*.safetensors")) and not any(
            self.artifacts_path.rglob("*.pt")
        ):
            raise ReaderUnavailable("Docling local model files are missing")
        try:
            self.version = "docling/" + importlib.metadata.version("docling")
        except importlib.metadata.PackageNotFoundError as exc:
            raise ReaderUnavailable("Docling package is unavailable") from exc
        self.memory_mb = memory_mb

    def read_page(self, data, page_no, deadline_s):
        # env vars restrict dependency downloads; socket denial below is the boundary.
        env = dict(
            os.environ,
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
            HF_HUB_DISABLE_TELEMETRY="1",
        )
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    __name__,
                    str(self.artifacts_path),
                    str(page_no),
                    str(self.memory_mb),
                ],
                input=data,
                capture_output=True,
                timeout=deadline_s,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError("structural_page_timeout") from exc
        if proc.returncode:
            raise ReaderUnavailable("local structural reader failed")
        if len(proc.stdout) > 20_000_000:
            raise ReaderUnavailable("structural output limit")
        return json.loads(proc.stdout)


def _convert(data, artifacts_path, page_no):
    from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
    from docling.datamodel.base_models import DocumentStream, InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions(
        artifacts_path=Path(artifacts_path),
        do_ocr=False,
        do_table_structure=True,
        enable_remote_services=False,
        generate_page_images=False,
        generate_picture_images=False,
    )
    converter = DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(
                pipeline_options=options, backend=PyPdfiumDocumentBackend
            )
        }
    )
    result = converter.convert(
        DocumentStream(name="stored.pdf", stream=io.BytesIO(data)),
        page_range=(page_no, page_no),
        raises_on_error=True,
    )
    return result.document.export_to_dict()


def _worker():
    import contextlib
    import resource
    import socket

    # Isolated child only: no URL, remote endpoint or model downloader can connect.
    def denied(*args, **kwargs):
        raise PermissionError("parser network disabled")

    socket.socket.connect = denied
    socket.socket.connect_ex = denied
    socket.create_connection = denied
    socket.getaddrinfo = denied
    resource.setrlimit(resource.RLIMIT_CPU, (120, 120))
    if sys.platform != "darwin":
        cap = int(sys.argv[3]) * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    data = sys.stdin.buffer.read(100_000_001)
    if len(data) > 100_000_000:
        raise ValueError("document byte limit")
    # Library diagnostics must not contaminate the JSON transport.
    with contextlib.redirect_stdout(sys.stderr):
        result = _convert(data, sys.argv[1], int(sys.argv[2]))
    sys.stdout.write(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    _worker()
