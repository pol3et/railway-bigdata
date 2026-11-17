"""Read E/N immutable text and publish checked claims inside J's lease fence."""

import json
import os
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

import psycopg
from jsonschema import Draft202012Validator, FormatChecker
from psycopg.rows import dict_row

from railway_engine.documents.parse.contracts import inline_schema, schema, validate
from railway_engine.documents.parse.publication import canonical_json, stable_id
from railway_engine.documents.parse.service import publication_role

from .extractor import ClaimExtractor
from .publication import ClaimPublisher, digest, ensure_current_primary


def _payload_schema():
    return inline_schema(schema("doc.claim_extract.payload", directory="jobs"))


def load_inputs(db, storage, payload, *, actor_context, verify_digest=True):
    Draft202012Validator(_payload_schema(), format_checker=FormatChecker()).validate(
        payload
    )
    if len(payload["passage_ids"]) > 10:
        raise ValueError("claim batches contain at most ten passages")
    ensure_current_primary(db, payload["reading_id"])
    with db.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT r.id,r.edition_id,r.status,r.role,r.input_manifest_sha,pr.parse_output_sha,d.id AS document_id,d.generation_manifest_sha,d.artifact_sha,d.title,
            d.issuer_label,d.issued_period,f.source_id,pr.reader_plan
            FROM core.reading r JOIN doc.parse_run pr ON pr.reading_id=r.id
            JOIN core.edition e ON e.id=r.edition_id JOIN raw.fetch f ON f.id=e.first_fetch_id
            JOIN doc.document d ON d.edition_id=e.id AND d.artifact_sha=f.artifact_sha WHERE r.id=%s""",
            (payload["reading_id"],),
        )
        source = cur.fetchone()
        if not source or source["status"] != "published" or source["role"] != "primary":
            raise ValueError("claims_require_published_primary_text")
        cur.execute(
            "SELECT p.*,pg.status AS page_status FROM doc.passage p LEFT JOIN doc.page pg ON (pg.reading_id,pg.page_no)=(p.reading_id,p.page_no) WHERE p.reading_id=%s AND p.id=ANY(%s::uuid[])",
            (payload["reading_id"], payload["passage_ids"]),
        )
        passages = {str(p["id"]): p for p in cur.fetchall()}
    from railway_engine.documents.publication.families import (
        reading_generations,
    )

    def manifest_body(sha):
        with db.cursor(row_factory=dict_row) as cur:
            row = cur.execute(
                "SELECT body FROM raw.manifest WHERE sha256=%s", (sha,)
            ).fetchone()
        if row is None:
            raise ValueError("source_generation_mismatch")
        return row["body"]

    selected = manifest_body(source["generation_manifest_sha"])["families"]
    deps = {k: selected[k] for k in ("passages", "tables")}
    if "source_generations" in payload:
        if payload["source_generations"] != deps:
            raise ValueError("source_generation_mismatch")
    else:
        # Legacy jobs have no dependency identity: only a single selected reading is safe.
        reading_generations(db, payload["reading_id"])
    if not deps["passages"]:
        raise ValueError("source_generation_mismatch")
    generation = manifest_body(deps["passages"])
    if not set(payload["passage_ids"]) <= {m["id"] for m in generation["members"]}:
        raise ValueError("source_generation_mismatch")
    if set(passages) != set(payload["passage_ids"]):
        raise ValueError("passage_reading_mismatch")
    with storage.open(
        source["artifact_sha"],
        {"purpose": "claim_original", "actor_context": actor_context},
    ):
        pass  # R verifies the original bytes before claims can use retained text.
    with storage.open(
        source["parse_output_sha"],
        {"purpose": "claim_source", "actor_context": actor_context},
    ) as stream:
        model = json.load(stream)
    validate("doc-model", model)
    if (
        model["parse"]["parse_run_id"] != payload["reading_id"]
        or model["document_key"] != source["artifact_sha"]
    ):
        raise ValueError("model_reading_mismatch")
    by_id = {
        stable_id(payload["reading_id"], b["block_id"]): b for b in model["blocks"]
    }
    original = []
    blocks = []
    pages = {p['page_no']: p for p in model.get('pages', [])}
    for pid in payload["passage_ids"]:
        b = by_id.get(pid)
        p = passages[pid]
        if not b or b["text"] != p["text"] or b["strength"] != p["strength"]:
            raise ValueError("passage_model_mismatch")
        original.append(b)
        blocks.append(
            dict(
                deepcopy(b),
                retention=p["retention"],
                page_status=p["page_status"] or "accepted",
                page_escalations=pages.get(p['page_no'], {}).get('route', {}).get('escalations', []),
            )
        )
    actual = (
        digest(dict(blocks=original, source_generations=payload["source_generations"]))
        if "source_generations" in payload
        else digest(original)
    )
    if verify_digest and payload["input_digest"] != actual:
        raise ValueError("input_digest_mismatch")
    return {
        "blocks": blocks,
        "input_digest": actual,
        "edition_id": str(source["edition_id"]),
        "source_id": str(source["source_id"]),
        "artifact_sha": source["artifact_sha"],
        "parse_output_sha": source["parse_output_sha"],
        "input_manifest_sha": source["input_manifest_sha"],
        "document_id": str(source["document_id"]),
        "generation_manifest_sha": source["generation_manifest_sha"],
        "metadata": (
            {
                "title": source["title"],
                "publisher": source["issuer_label"],
                "issued_period": str(source["issued_period"])
                if source["issued_period"]
                else None,
            }
            | source["reader_plan"].get("metadata", {})
        ),
    }


def claim_payload(
    db, storage, reading_id, passage_ids, *, model, prompt_version, actor_context
):
    payload = {
        "reading_id": str(reading_id),
        "passage_ids": list(map(str, passage_ids)),
        "role": "doc.claim_extract",
        "model": model,
        "prompt_version": prompt_version,
        "input_digest": "0" * 64,
    }
    with db.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            "SELECT m.body FROM doc.document d JOIN core.reading r ON r.edition_id=d.edition_id JOIN raw.manifest m ON m.sha256=d.generation_manifest_sha WHERE r.id=%s",
            (reading_id,),
        ).fetchone()
    if row is None:
        raise ValueError("source_generation_mismatch")
    payload["source_generations"] = {
        k: row["body"]["families"][k] for k in ("passages", "tables")
    }
    payload["input_digest"] = load_inputs(
        db, storage, payload, actor_context=actor_context, verify_digest=False
    )["input_digest"]
    return payload


class ClaimService:
    def __init__(
        self,
        read_connection,
        storage,
        extractor,
        publisher,
        *,
        writer_role="doc_writer",
        output_dir=None,
    ):
        self.db, self.storage, self.extractor, self.publisher = (
            read_connection,
            storage,
            extractor,
            publisher,
        )
        self.writer_role = writer_role
        self.output_dir = Path(output_dir) if output_dir else None

    def run(self, ctx, payload):
        if (
            payload["model"] != self.extractor.gateway.profile.model_id
            or payload["prompt_version"] != self.extractor.prompt_version
        ):
            raise ValueError("claim_model_or_prompt_drift")
        inputs = load_inputs(
            self.db,
            self.storage,
            payload,
            actor_context={
                "workspace_id": str(ctx.request.workspace_id),
                "user_id": str(ctx.request.user_id) if ctx.request.user_id else None,
            },
        )
        report = self.extractor.extract(
            inputs["blocks"],
            metadata=inputs["metadata"],
            run_ref={
                "kind": "job",
                "run_id": str(ctx.claim.run["id"]),
                "reading_id": payload["reading_id"],
                "step": "claims",
            },
        )
        source_blocks = {b['block_id']: b for b in inputs['blocks']}
        for checked in report['checks']:
            block = source_blocks.get(checked['extraction']['block_id'])
            checked['source_page'] = (dict(status=block['page_status'], escalations=block['page_escalations'])
                                      if block is not None else None)
        with ctx.jobs.publication(ctx.claim) as connection:
            with publication_role(connection, self.writer_role):
                body = claim_inputs(self.db, inputs, payload, report)
                result = self.publisher(connection).publish(
                    inputs,
                    payload,
                    report,
                    str(ctx.claim.run["id"]),
                    input_manifest=body,
                    family_update=dict(
                        families=["claims"],
                        pages=None,
                        expected_manifest_sha=inputs["generation_manifest_sha"],
                    ),
                )
            ctx.jobs.complete(ctx.claim, result, connection=connection)
        if self.output_dir:
            self.output_dir.mkdir(parents=True, exist_ok=True)
            target = self.output_dir / (str(ctx.claim.run["id"]) + ".json")
            temporary = target.with_suffix(".partial")
            temporary.write_bytes(
                canonical_json(
                    {
                        "schema_version": "claim-measurements/1",
                        "source_hash": inputs["artifact_sha"],
                        "result": result,
                        "report": report,
                    }
                )
            )
            temporary.replace(target)
        return result


def configured_profile(config, qualification, payload, environ=None):
    from railway_engine.models.composition import resolve_profile
    from railway_engine.models.cli import require_live_configuration
    from railway_engine.models.settings import ModelUnavailable
    profile = resolve_profile(environ, profile_name=config['profile'], record=qualification)
    if profile.model_id != payload['model']:
        raise ModelUnavailable('Claim model differs from qualified profile')
    require_live_configuration(profile, environ)
    profile.capability_record_sha = config['qualification_sha']
    return profile


@contextmanager
def configured_service(ctx, payload):
    """Compose the live profile using its owner-provisioned environment/path."""
    from railway_engine.models import Gateway, PostgresLedger, load_settings
    from railway_engine.models.settings import budget_limits_from_environment
    from railway_engine.storage import Storage

    config = json.loads(Path(os.environ["RAIL_NEWS_CONFIG"]).read_text())
    if set(config) != {
        "profile",
        "qualification_sha",
        "model_source_id",
        "prompt_version",
        "output_dir",
    }:
        raise ValueError("invalid_news_config")
    settings = load_settings(Path(__file__).resolve().parents[4] / "config/roles.yaml")
    with (
        psycopg.connect(
            os.environ["RAIL_ADMIN_RO_DATABASE_URL"], autocommit=True
        ) as reader,
        psycopg.connect(os.environ["RAIL_DATABASE_URL"], autocommit=True) as store_db,
    ):
        storage = Storage(os.environ["RAIL_RAW_ROOT"], store_db)
        with storage.open(
            config["qualification_sha"],
            {
                "purpose": "model_qualification",
                "actor_context": {"workspace_id": str(ctx.request.workspace_id)},
            },
        ) as stream:
            qualification = json.load(stream)
        profile = configured_profile(config, qualification, payload)
        gateway = Gateway(
            PostgresLedger(os.environ["RAIL_DATABASE_URL"]),
            storage,
            settings,
            profile,
            workspace_id=str(ctx.request.workspace_id),
            source_id=config["model_source_id"],
            budget_limits=budget_limits_from_environment(),
            interactive_window=os.environ.get('RAIL_MODEL_BATCH_WINDOW') != '1',
        )
        yield ClaimService(
            reader,
            storage,
            ClaimExtractor(gateway, prompt_version=config["prompt_version"],
                           complete_passage=os.environ.get('RAIL_CLAIM_COMPLETE_PASSAGE') == '1'),
            lambda connection: ClaimPublisher(
                connection,
                Storage(os.environ["RAIL_RAW_ROOT"], connection),
                read_connection=reader,
            ),
            output_dir=config["output_dir"],
        )


def claim_inputs(connection, inputs, payload, report):
    from railway_engine.documents.publication.lineage import input_manifest, input_entry

    if not inputs.get("input_manifest_sha") or not inputs.get(
        "generation_manifest_sha"
    ):
        raise ValueError("Unproven claim source; replay required")
    entries = [
        input_entry(inputs["artifact_sha"], "data", "sha256:" + inputs["artifact_sha"]),
        input_entry(inputs["parse_output_sha"], "attachment", "parse-output/1"),
    ]
    with connection.cursor(row_factory=dict_row) as cur:
        calls = cur.execute(
            "SELECT id,response_artifact_sha,model_id,model_revision FROM ops.model_call WHERE id=ANY(%s::uuid[])",
            (report["attempt_ids"],),
        ).fetchall()
    if {str(c["id"]) for c in calls} != set(report["attempt_ids"]) or any(
        not c["response_artifact_sha"] for c in calls
    ):
        raise ValueError("Model response input unavailable")
    for call in calls:
        entry = input_entry(
            call["response_artifact_sha"], "attachment", "model-response/1"
        )
        if entry not in entries:
            entries.append(entry)
    return input_manifest(
        entries,
        processor_key="doc.claim_extract@1",
        processor_version="1",
        code_path=__file__,
        settings={
            "payload": payload,
            "profile": report["profile"],
            "prompt_version": payload["prompt_version"],
        },
        pages=[],
        models=[
            dict(
                name=c["model_id"],
                revision=c["model_revision"] or "provider-unversioned",
            )
            for c in calls
        ],
        parents=[inputs["input_manifest_sha"]],
    )
