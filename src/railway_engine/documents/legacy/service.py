"""Parse adapter for an already retained operator conversion.

The normal parser has no converter/OCI client and never reconverts on a retry.
The caller must explicitly supply the approved image inventory and both byte
artifacts. The operator-side conversion boundary is a separate operation.
"""
from copy import deepcopy
import hashlib
from pathlib import Path

from railway_engine.documents.native.worker import NativeReader
from railway_engine.documents.parse.contracts import validate

from .boundary import MAX_BYTES
from .preparation import prepare_legacy


class LegacyParser:
    def __init__(self, storage, handoff, conversion, *, run_id, accepted_images, reader=None,pdf_reader=None):
        self.storage, self.handoff, self.conversion = storage, deepcopy(handoff), deepcopy(conversion)
        self.run_id, self.accepted_images = run_id, frozenset(accepted_images)
        self.reader = reader or NativeReader()
        self.pdf_reader=pdf_reader
        self.prepared = None
        self.measurements = {}

    @property
    def recipe_settings(self):
        receipt = self.conversion.receipt
        folder = Path(__file__).parent
        code = {path.name:hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(folder.glob("*.py"))}
        return dict(legacy=dict(original_sha256=receipt["original_sha256"],
                                converted_sha256=receipt["converted_sha256"],
                                image_digest=receipt["image_digest"], converter_version=receipt["converter_version"],
                                policy=deepcopy(receipt["policy"]), code=code))

    def parse_structure(self, artifact_sha, hints, policy):
        if artifact_sha != self.handoff["artifact_sha256"]:
            raise ValueError("legacy_artifact_mismatch")
        validate("handoff", self.handoff)
        validate("internal-ports", policy, "Policy")
        expected = dict(media_type=self.handoff["media_type"], language_hint=self.handoff["language_hint"],
                        doc_type_hint=self.handoff["doc_type_hint"], page_range=self.handoff["pages"])
        if hints != expected or hints["page_range"] is not None:
            raise ValueError("legacy_hints_mismatch")
        if policy["vision_token_budget"]:
            raise ValueError("legacy_model_budget_must_be_zero")
        with self.storage.open(artifact_sha, dict(purpose="parse", evidence_id=None,
                                                actor_context=self.handoff["context"])) as stream:
            original = stream.read(MAX_BYTES + 1)
        if self.conversion.receipt["mode"]=="pdf_fallback":
            from .pdf_fallback import prepare_pdf_fallback
            self.prepared=prepare_pdf_fallback(original,self.handoff,self.conversion,self.run_id,
                accepted_images=self.accepted_images,reader=self.pdf_reader)
        else:
            self.prepared = prepare_legacy(original, self.handoff, self.conversion, self.run_id,
                accepted_images=self.accepted_images,
                reader=lambda raw, media: self.reader.read(raw, media, min(60, policy["deadline_s"])))
        self.measurements = dict(character_count=sum(len(b["text"]) for b in self.prepared.model["blocks"]),
                                 model_calls=0, converter_version=self.conversion.receipt["converter_version"],
                                 effective_strength="text_layer_unchecked", numeric_eligibility="unqualified")
        return self.prepared.model


def normalize_legacy(prepared):
    """Preserve raw tables; converter-rewritten numbers are not original grounding."""
    tables = deepcopy(prepared.model["tables"])
    cells = [cell for table in tables for cell in table["cells"]]
    value = dict(tables=tables, cells=cells, evidence_selectors=[],
                 checks=[check for table in tables for check in table["checks"]],
                 counts=dict(tables=len(tables), cells=len(cells), flags=sum(len(c["flags"]) for c in cells)))
    validate("internal-ports", value, "NormalizedTables")
    return value
