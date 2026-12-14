"""Retained conversion jobs. Operator conversion is never invoked here."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
import json
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from jsonschema import Draft202012Validator

from railway_engine.documents.parse.contracts import inline_schema, validate
from railway_engine.documents.parse.publication import canonical_json
from railway_engine.documents.parse.service import ParseService
from railway_engine.documents.native.sources import digest
from railway_engine.storage import Storage

from .boundary import Conversion, MAX_BYTES
from .packet import pinned_image, validate_conversion
from .publication import LegacyPublisher
from .service import LegacyParser, normalize_legacy


def processor_manifests():
    items=json.loads(Path(__file__).with_name("processors.json").read_text(encoding="utf-8"))
    for item in items:
        for name in ("payload_schema","result_schema"):
            item[name]=inline_schema({"$ref":item[name]})
        item["backoff"]={"base_s":item["backoff"]["initial_s"],"cap_s":item["backoff"]["maximum_s"]}
        item["test_ref"]={"duplicate":item["test_ref"]["duplicate_effect"],"killed":item["test_ref"]["killed_at_publication"]}
    return items


def register_processors(jobs):
    for item in processor_manifests():jobs.register(item)


def configuration_digest(config):
    folder=Path(__file__).parent
    code={p.relative_to(folder.parent).as_posix():digest(p.read_bytes())
          for package in (folder,folder.parent/"native") for p in sorted(package.glob("*.py"))}
    code["legacy/processors.json"]=digest((folder/"processors.json").read_bytes())
    return digest(canonical_json(dict(config=config,code=code)))


def read_config():
    path=os.environ.get("RAIL_LEGACY_PARSE_CONFIG")
    if not path:raise ValueError("legacy parser configuration is required")
    config=json.loads(Path(path).read_text(encoding="utf-8"))
    if (set(config)!={"policy","embedding","claims","output_dir","approved_images"}
        or not isinstance(config["approved_images"],list) or not 1<=len(config["approved_images"])<=32
        or any(not pinned_image(value) for value in config["approved_images"])):
        raise ValueError("invalid legacy parser configuration")
    validate("internal-ports",config["policy"],"Policy")
    if config["policy"]["vision_token_budget"]:raise ValueError("legacy_model_budget_must_be_zero")
    return config


def retained_inputs(storage,payload,actor,approved_images):
    original_sha=payload["handoff"]["artifact_sha256"]
    content=[]
    for sha,limit in ((original_sha,MAX_BYTES),(payload["converted_sha256"],MAX_BYTES),(payload["receipt_sha256"],16384)):
        row=storage._row(sha)
        if (not row or row["byte_count"]>limit or
            (sha!=original_sha and row["source_artifact_sha"]!=original_sha)):
            raise ValueError("legacy_retained_artifact_binding")
        with storage.open(sha,dict(purpose="parse",actor_context=actor)) as stream:
            data=stream.read(limit+1)
        if len(data)>limit or digest(data)!=sha:raise ValueError("legacy_retained_artifact_binding")
        content.append(data)
    original,converted,receipt=content
    metadata=json.loads(receipt)
    if metadata.get("version")=="legacy-conversion/2":
        from .in_container import validate_native_failure
        from .reader_conversion import ReaderFallbackConversion
        proof=validate_native_failure(metadata.get("native_failure"))
        sha=proof["artifact_sha256"]
        row=storage._row(sha)
        if not row or row["source_artifact_sha"]!=original_sha or row["byte_count"]>MAX_BYTES:
            raise ValueError("legacy_retained_artifact_binding")
        with storage.open(sha,dict(purpose="parse",actor_context=actor)) as stream:native=stream.read(MAX_BYTES+1)
        if len(native)>MAX_BYTES or digest(native)!=sha:raise ValueError("legacy_retained_artifact_binding")
        conversion=ReaderFallbackConversion(converted,metadata,native)
    else:conversion=Conversion(converted,metadata)
    validate_conversion(original,conversion)
    if conversion.receipt["image_digest"] not in approved_images:
        raise ValueError("legacy_unapproved_converter_image")
    return original,conversion


def publication_type_for(prepared):
    schema=prepared.source_map.get("schema_version")
    if schema=="legacy-source-map/1":return LegacyPublisher
    if schema=="legacy-pdf-source-map/1":
        from .pdf_publication import PDFPublisher
        return PDFPublisher
    raise ValueError("legacy prepared representation is unsupported")


@contextmanager
def configured_service(ctx,payload):
    if os.environ.get("RAIL_LEGACY_FORMATS_ENABLED")!="1":
        raise ValueError("legacy routing is disabled pending integration acceptance")
    try:Draft202012Validator(processor_manifests()[0]["payload_schema"]).validate(payload)
    except Exception:raise ValueError("legacy payload contract violation") from None
    config=read_config()
    if payload["config_digest"]!=configuration_digest(config):
        raise ValueError("legacy configuration identity mismatch")
    request=deepcopy(payload["handoff"])
    actor=request["context"]
    for key,value in asdict(ctx.request).items():
        expected=str(value) if value is not None else None
        if key=="root_run_id" and actor[key] is None:actor[key]=expected
        elif actor[key]!=expected:raise ValueError("legacy handoff context differs from runner")
    key=ctx.claim.processor["processor_key"]
    if key not in {m["processor_key"] for m in processor_manifests()}:
        raise ValueError("legacy processor mismatch")
    policy=dict(config["policy"],mode=request["trigger"])
    validate("internal-ports",policy,"Policy")
    with (psycopg.connect(os.environ["RAIL_ADMIN_RO_DATABASE_URL"],autocommit=True,row_factory=dict_row) as reader,
          psycopg.connect(os.environ["RAIL_DATABASE_URL"],autocommit=True) as storage_db):
        editions=reader.execute("SELECT e.id FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id "
            "WHERE f.artifact_sha=%s AND e.captured_at=%s AND f.requested_uri=%s ORDER BY e.id",
            (request["artifact_sha256"],request["captured_at"],request["source_url"])).fetchall()
        if len(editions)!=1:raise ValueError("legacy handoff must resolve to one captured edition")
        root=os.environ["RAIL_RAW_ROOT"]
        storage=Storage(root,storage_db)
        original,conversion=retained_inputs(storage,payload,actor,config["approved_images"])
        parser=LegacyParser(storage,request,conversion,run_id=str(ctx.claim.run["id"]),accepted_images=config["approved_images"])
        context=dict(edition_id=str(editions[0]["id"]),processor_key=key,processor_version="1",
                     config_digest=payload["config_digest"],role="primary",context=actor)
        def publisher(connection):
            return publication_type_for(parser.prepared)(connection,Storage(root,connection),parser.prepared,original,conversion.converted,
                read_connection=reader,policy=policy,
                doc_type=request["doc_type_hint"] if request["doc_type_hint"] in {"audit_report","procurement_notice"} else "report")
        yield ParseService(parser,lambda sha:dict(artifact_sha=sha,renderer_version="unpaginated/1",pages=[]),
            lambda draft:normalize_legacy(parser.prepared),publisher,context,policy=policy,
            embedding=config["embedding"],claims=config["claims"],output_dir=config["output_dir"],writer_role="doc_writer")


def parse_job(ctx,payload):
    with configured_service(ctx,payload) as service:
        return service.run(ctx,payload["handoff"])
