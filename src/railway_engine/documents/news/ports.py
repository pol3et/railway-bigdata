"""HTML implementation of C's parse_structure port; publication is N-owned."""

from uuid import uuid4
from time import perf_counter

from railway_engine.documents.parse.contracts import validate

from .html import MAX_WARC, read_warc
from .publication import document_model
from .preparation import PreparedNews


class NewsParser:
    def __init__(self, storage, handoff, *, run_id):
        validate("handoff", handoff)
        self.storage, self.handoff, self.run_id = storage, handoff, run_id
        self.measurements = {}
        self.prepared = None

    def parse_structure(self, artifact_sha, hints, policy):
        started = perf_counter()
        self.prepared = None
        validate(
            "internal-ports",
            {"artifact_sha": artifact_sha, "hints": hints, "policy": policy},
            "ParseStructureRequest",
        )
        if (
            artifact_sha != self.handoff["artifact_sha256"]
            or hints["media_type"] != "application/warc"
        ):
            raise ValueError("html_handoff_mismatch")
        if hints.get("page_range") is not None:
            raise ValueError("html_has_no_pages")
        if (
            self.handoff["retention"] != "original_bytes"
            or self.handoff["display"] != "excerpt"
        ):
            raise ValueError("F19_requires_full_retention_excerpt_display")
        with self.storage.open(
            artifact_sha, {"purpose": "parse", "actor_context": self.handoff["context"]}
        ) as stream:
            data = stream.read(MAX_WARC + 1)
        article = read_warc(data, self.handoff["source_url"], expected_sha=artifact_sha)
        self.measurements = {
            "characters": sum(len(b["text"]) for b in article["blocks"]),
            "paragraphs": len(article["blocks"]),
            "tables": len(article["tables"]),
            "instruction_like": sum(
                "instruction_like" in b["flags"] for b in article["blocks"]
            ),
        }
        model = document_model(article, self.handoff, self.run_id, str(uuid4()))
        self.prepared = PreparedNews(article, model, perf_counter() - started)
        return model
