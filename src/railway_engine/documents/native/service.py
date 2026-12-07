"""Compose native reading with the existing publication fence and continuations."""
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.publication import canonical_json
from railway_engine.documents.parse.service import ParseService,effective_policy

from .admission import MAX_BYTES, NativeInputError
from .preparation import prepare_native
from .publication import NativePublisher
from .tables import normalize_native
from .worker import NativeReader
from .policy import enabled


class NativeParser:
    def __init__(self, storage, handoff, *, run_id, reader=None):
        self.storage, self.handoff, self.run_id = storage, handoff, run_id
        self.reader = reader or NativeReader()
        self.prepared = None
        self.data = None
        self.measurements = {}

    @property
    def recipe_settings(self):
        code = {p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(Path(__file__).parent.glob("*.py"))}
        return dict(native=dict(code=code, backend=self.prepared.source_map["backend"] if self.prepared else None))

    def parse_structure(self, artifact_sha, hints, policy):
        if artifact_sha != self.handoff["artifact_sha256"]:
            raise NativeInputError("native_artifact_mismatch")
        validate("handoff", self.handoff)
        validate("internal-ports", policy, "Policy")
        expected = dict(media_type=self.handoff["media_type"], language_hint=self.handoff["language_hint"],
                        doc_type_hint=self.handoff["doc_type_hint"], page_range=self.handoff["pages"])
        if hints != expected or hints["page_range"] is not None:
            raise NativeInputError("native_hints_mismatch")
        if policy["vision_token_budget"]:
            raise NativeInputError("native_model_budget_must_be_zero")
        with self.storage.open(artifact_sha, dict(purpose="parse", evidence_id=None,
                                                actor_context=self.handoff["context"])) as stream:
            data = stream.read(MAX_BYTES + 1)
        self.prepared = prepare_native(data, self.handoff, self.run_id,
            reader=lambda raw, media:self.reader.read(raw, media, min(60, policy["deadline_s"])))
        self.data = data
        self.measurements = dict(character_count=sum(len(b["text"]) for b in self.prepared.model["blocks"]),
                                 model_calls=0, backend=self.prepared.backend["backend"],
                                 seconds=self.prepared.seconds)
        return self.prepared.model


@contextmanager
def configured_native_service(ctx, payload):
    from railway_engine.storage import Storage
    from railway_engine.documents.parse.jobs import processor_manifests

    validate("handoff", payload)
    if not enabled():
        raise ValueError("native routing is disabled pending integration acceptance")
    path = os.environ.get("RAIL_PARSE_CONFIG")
    if not path:
        raise ValueError("RAIL_PARSE_CONFIG is required")
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if set(config) - {"ocr_config"} != {"policy", "embedding", "claims", "publisher_family", "output_dir", "docling_artifacts_path"}:
        raise ValueError("invalid native parser configuration")
    expected = next(m for m in processor_manifests(config)
                    if m["processor_key"] == ctx.claim.processor["processor_key"])
    if expected["idempotency_template"] != ctx.claim.processor["idempotency_template"]:
        raise ValueError("native configuration differs from registered job identity")
    policy = effective_policy(config["policy"],expected["processor_key"],payload["trigger"])
    validate("internal-ports", policy, "Policy")
    if policy["vision_token_budget"]:
        raise ValueError("native_model_budget_must_be_zero")
    with (psycopg.connect(os.environ["RAIL_ADMIN_RO_DATABASE_URL"], autocommit=True, row_factory=dict_row) as reader,
          psycopg.connect(os.environ["RAIL_DATABASE_URL"], autocommit=True) as storage_db):
        editions = reader.execute(
            "SELECT e.id FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id "
            "WHERE f.artifact_sha=%s AND e.captured_at=%s ORDER BY e.id",
            (payload["artifact_sha256"], payload["captured_at"])).fetchall()
        if len(editions) != 1:
            raise ValueError("handoff must resolve to exactly one stored edition")
        actor = dict(payload["context"])
        for key, value in asdict(ctx.request).items():
            actual = str(value) if value is not None else None
            if key == "root_run_id" and actor[key] is None:
                actor[key] = actual
            elif actor[key] != actual:
                raise ValueError("handoff context differs from runner context")
        raw_root = os.environ["RAIL_RAW_ROOT"]
        parser = NativeParser(Storage(raw_root, storage_db), payload, run_id=str(ctx.claim.run["id"]))
        options = dict(locale=payload["language_hint"] or "und", publisher_family=config["publisher_family"],
                       symbol_policy_version="1")
        context = dict(edition_id=str(editions[0]["id"]), processor_key=expected["processor_key"],
                       processor_version="1", role="primary", context=actor,
                       config_digest=hashlib.sha256(canonical_json(dict(
                           config=config, identity=expected["idempotency_template"],
                           hints={k:payload[k] for k in ("pages", "language_hint", "doc_type_hint", "retention", "display", "rights_case")}))).hexdigest())
        def publisher(connection):
            return NativePublisher(connection, Storage(raw_root, connection), parser.prepared,
                table_options=options, read_connection=reader, policy=policy,
                doc_type=payload["doc_type_hint"] if payload["doc_type_hint"] in {"audit_report", "procurement_notice"} else "report")
        yield ParseService(parser,
            lambda sha:dict(artifact_sha=sha, renderer_version="unpaginated/1", pages=[]),
            lambda draft:normalize_native(parser.prepared, parser.data, options), publisher, context,
            policy=policy, embedding=config["embedding"], claims=config["claims"],
            output_dir=config["output_dir"], writer_role="doc_writer",continuations=expected["continuations"])
