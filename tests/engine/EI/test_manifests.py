"""U1/U10/U13/U16: exact bytes, explicit lineage and fail-closed bounds."""

import copy
import hashlib
import json

import pytest


def api():
    from railway_engine.storage import manifests

    return manifests


def body():
    return dict(
        version=1,
        inputs=[dict(sha256="a" * 64, role="data", version="1", member_path=None)],
        parent_manifests=[],
        recipe=dict(
            processor_key="fixture@1",
            processor_version="1",
            code_sha256="b" * 64,
            models=[],
            pages=[1, 3],
            settings={"text": "🚆e\u0301"},
        ),
    )


def test_exact_encoding_and_roundtrip():
    m = api()
    value = body()
    raw = m.canonical_bytes(value)
    assert (
        raw
        == json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    )
    assert m.decode_manifest(raw) == value
    assert "e\u0301".encode() in raw
    assert m.validate_manifest("input_manifest", value) == value


@pytest.mark.parametrize("raw", [b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}'])
def test_duplicate_keys_and_nonfinite_rejected(raw):
    with pytest.raises(ValueError):
        api().decode_manifest(raw)


@pytest.mark.parametrize(
    "mutation",
    ["duplicate", "version", "pages", "empty", "unknown", "oversize", "path"],
)
def test_invalid_lineage_rejected(mutation):
    value = body()
    if mutation == "duplicate":
        value["inputs"] *= 2
    if mutation == "version":
        value["inputs"].append(dict(value["inputs"][0], role="codes", version="2"))
    if mutation == "pages":
        value["recipe"]["pages"] = [3, 1, 1]
    if mutation == "empty":
        value["inputs"] = []
    if mutation == "unknown":
        value["unexpected"] = True
    if mutation == "oversize":
        value["recipe"]["settings"]["large"] = "x" * (8 * 1024 * 1024)
    if mutation == "path":
        value["inputs"][0]["member_path"] = "../escape"
    with pytest.raises(ValueError):
        api().validate_manifest("input_manifest", value)


def test_same_bytes_can_have_two_roles():
    value = body()
    value["inputs"].append(dict(value["inputs"][0], role="codes"))
    assert api().validate_manifest("input_manifest", value) == value


def test_changed_codes_change_idempotency():
    from railway_engine.documents.publication.lineage import config_digest

    assert config_digest("a" * 64, "b" * 64) != config_digest("a" * 64, "c" * 64)


def test_registry_retains_every_input(inputs, db):
    value = inputs.body()
    for role in ("structure", "codes"):
        value["inputs"].append(
            dict(
                sha256=inputs.put(role.encode()),
                role=role,
                version="2026-01",
                member_path=None,
            )
        )
    sha = inputs.register(value)
    stored = db.execute(
        "SELECT body FROM raw.manifest WHERE sha256=%s", (sha,)
    ).fetchone()[0]
    assert stored == value
    assert sha == hashlib.sha256(api().canonical_bytes(value)).hexdigest()
    assert inputs.register(value) == sha


@pytest.mark.parametrize("fault", ["missing", "corrupt"])
def test_physical_inputs_checked_before_registration(inputs, fault):
    path = inputs.store.root / inputs.store.key(inputs.data)
    if fault == "missing":
        path.unlink()
    else:
        path.write_bytes(b"corrupt")
    with pytest.raises((OSError, RuntimeError, ValueError)):
        inputs.register()
