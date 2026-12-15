"""A legacy job pins retained inputs; neither payload nor model enables conversion."""
from contextlib import nullcontext
from copy import deepcopy
import json

import pytest

from .test_legacy_preparation import control


def envelope():
    raw, conversion, handoff = control("doc")
    from railway_engine.documents.parse.publication import canonical_json
    from hashlib import sha256
    return dict(handoff=handoff, converted_sha256=conversion.receipt["converted_sha256"],
                receipt_sha256=sha256(canonical_json(conversion.receipt)).hexdigest(), config_digest="f" * 64)


def test_legacy_processors_pin_closed_inputs_and_have_no_network_or_model_cost():
    from jsonschema import Draft202012Validator
    from railway_engine.documents.legacy.jobs import processor_manifests
    from railway_engine.jobs.registry import validate_manifest
    from railway_engine.jobs.runner import payload_identity
    items = processor_manifests()
    assert {m["processor_key"] for m in items} == {"doc.legacy_parse@1", "doc.legacy_parse_on_request@1"}
    request = envelope()
    for item in items:
        validate_manifest(item)
        validator = Draft202012Validator(item["payload_schema"])
        validator.validate(request)
        assert not validator.is_valid(dict(request, docker_socket="/var/run/docker.sock"))
        assert item["network"] == "none" and item["cost_class"] == "none"
        assert item["concurrency_cap"] == 1
        changed = deepcopy(request)
        changed["converted_sha256"] = "a" * 64
        assert payload_identity(item, request) != payload_identity(item, changed)
        changed = deepcopy(request)
        changed["config_digest"] = "a" * 64
        assert payload_identity(item, request) != payload_identity(item, changed)


def test_bootstrap_discovers_new_legacy_handlers_without_changing_old_parse_keys():
    from railway_engine.jobs.bootstrap import manifests
    keys={m["processor_key"] for m in manifests()}
    assert {"doc.parse@1","doc.parse_on_request@1","doc.legacy_parse@1","doc.legacy_parse_on_request@1"} <= keys


def test_legacy_job_default_gate_starts_no_connection(monkeypatch):
    from railway_engine.documents.legacy.jobs import configured_service
    monkeypatch.delenv("RAIL_LEGACY_FORMATS_ENABLED", raising=False)
    with pytest.raises(ValueError, match="legacy routing is disabled"):
        with configured_service(object(), envelope()):
            pytest.fail("default legacy gate escaped")


def test_changed_deployment_recipe_refuses_before_connections(tmp_path, monkeypatch):
    from railway_engine.documents.legacy.jobs import configured_service
    monkeypatch.setenv("RAIL_LEGACY_FORMATS_ENABLED", "1")
    raw, conversion, handoff = control("doc")
    config = dict(policy=dict(mode="batch", max_rung="R1", vision_token_budget=0, deadline_s=120),
                  embedding=dict(embedding_model="BAAI/bge-m3", model_revision="5617a9f61b028005a4858fdac845db406aefb181", keyword_engine="builtin"),
                  claims=dict(model="unqualified", prompt_version="claims-v1"),
                  output_dir=None, approved_images=[conversion.receipt["image_digest"]])
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(config))
    monkeypatch.setenv("RAIL_LEGACY_PARSE_CONFIG", str(path))
    def forbidden(*args, **kwargs):
        raise AssertionError("Changed configuration must fail before DB access")
    monkeypatch.setattr("psycopg.connect", forbidden)
    with pytest.raises(ValueError, match="legacy configuration identity mismatch"):
        with configured_service(object(), envelope()):
            pytest.fail("changed recipe escaped")


@pytest.mark.parametrize("case",["valid","foreign_parent","image"])
def test_worker_reads_only_pinned_original_and_conversion_artifacts(case):
    from io import BytesIO
    from railway_engine.documents.legacy.jobs import retained_inputs
    from railway_engine.documents.parse.publication import canonical_json
    raw,conversion,handoff=control("doc")
    payload=envelope()
    # envelope() has its own request context, but all byte identities are fixed.
    content={handoff["artifact_sha256"]:raw,payload["converted_sha256"]:conversion.converted,
             payload["receipt_sha256"]:canonical_json(conversion.receipt)}
    opened=[]
    class Store:
        def _row(self,sha):
            return dict(byte_count=len(content[sha]),source_artifact_sha=("a"*64 if case=="foreign_parent" else handoff["artifact_sha256"]))
        def open(self,sha,options):
            opened.append(sha)
            return BytesIO(content[sha])
    approved={conversion.receipt["image_digest"]} if case!="image" else {"sha256:"+"f"*64}
    if case=="valid":
        assert retained_inputs(Store(),payload,handoff["context"],approved)==(raw,conversion)
        assert opened==list(content)
    else:
        with pytest.raises(ValueError,match="legacy_"):
            retained_inputs(Store(),payload,handoff["context"],approved)


def test_worker_can_load_a_retained_pdf_with_its_failed_native_candidate():
    from io import BytesIO
    from hashlib import sha256
    from .legacy_pdf_controls import v2_control
    from railway_engine.documents.legacy.jobs import retained_inputs,publication_type_for
    from railway_engine.documents.legacy.pdf_publication import PDFPublisher
    from railway_engine.documents.parse.publication import canonical_json
    from types import SimpleNamespace
    original,conversion,handoff=v2_control()
    receipt=canonical_json(conversion.receipt)
    payload=dict(handoff=handoff,converted_sha256=sha256(conversion.converted).hexdigest(),receipt_sha256=sha256(receipt).hexdigest(),config_digest="f"*64)
    content={handoff["artifact_sha256"]:original,payload["converted_sha256"]:conversion.converted,
        payload["receipt_sha256"]:receipt,conversion.receipt["native_failure"]["artifact_sha256"]:conversion.native_attempt}
    class Store:
        def _row(self,sha):return dict(byte_count=len(content[sha]),source_artifact_sha=handoff["artifact_sha256"])
        def open(self,sha,options):return BytesIO(content[sha])
    assert retained_inputs(Store(),payload,handoff["context"],{conversion.receipt["image_digest"]})==(original,conversion)
    assert publication_type_for(SimpleNamespace(source_map=dict(schema_version="legacy-pdf-source-map/1"))) is PDFPublisher
