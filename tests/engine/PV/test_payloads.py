import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator, FormatChecker, ValidationError

from railway_engine.acquisition.gateway import handlers
from railway_engine.acquisition.projects import adapter, portfolio
from railway_engine.acquisition.stats.adapter import (
    StatisticsAdapter,
    continuations_for,
)
from railway_engine.acquisition.stats.service import source_specs

ROOT = Path(__file__).resolve().parents[3]


def handoff(url):
    return dict(
        source_url=url,
        artifact_sha256="a" * 64,
        captured_at="2026-11-16T04:00:00+04:00",
        fetch_id=str(uuid4()),
    )


def project_callback():
    source = str(uuid4())
    adapter.register(source)
    return handlers.source_for(source)


@pytest.mark.parametrize("kind", ["projects", "beneficiaries", "locations"])
def test_payload_cinea_uses_parser_v2(kind):
    source = project_callback()
    item = next(i for i in source.spec["items"] if i["id"] == kind)
    data = handoff(item["url"])
    payload = list(source.continuations(data))[0]["payload"]
    assert payload["parser_version"] == "2"
    assert payload["config_digest"] == portfolio.digest(
        {"parser": "cinea_csv@2", "kind": kind}
    )
    assert payload["fetch_id"] == data["fetch_id"]
    assert payload["captured_at"] == "2026-11-16T00:00:00Z"
    validate("projects", payload)


@pytest.mark.parametrize("dataset", ["rail_pa_total", "rail_pa_quartal", "sza0016"])
def test_payload_stats_keeps_fetch_id(dataset):
    spec = next(s for s in source_specs() if dataset in s["datasets"])
    source = str(uuid4())
    ref = next(
        r
        for r in StatisticsAdapter(source).discover(None, spec, None)
        if r["item_key"] == dataset + ":data"
    )
    data = handoff(ref["url"])
    data["input_manifest_sha"] = "c" * 64
    payload = continuations_for(spec, source)(data)[0]["payload"]
    assert payload["fetch_id"] == data["fetch_id"]
    assert len(payload) == 8 and payload["parser_version"] == "1"
    assert payload["input_manifest_sha"] == data["input_manifest_sha"]
    assert payload["captured_at"] == "2026-11-16T00:00:00Z"
    validate("stats", payload)


def validate(kind, payload):
    schema = json.loads(
        (ROOT / f"contracts/jobs/acq.{kind}_parse.payload.schema.json").read_text()
    )
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(payload)


def test_payload_schema_parity():
    manifest = json.loads(
        (ROOT / "src/railway_engine/acquisition/stats/processors.json").read_text()
    )
    assert manifest["payload_schema"] == json.loads(
        (ROOT / "contracts/jobs/acq.stats_parse.payload.schema.json").read_text()
    )


@pytest.mark.parametrize(
    "field,value",
    [("fetch_id", None), ("fetch_id", "bad"), ("captured_at", "2026-01-01T00:00:00")],
)
@pytest.mark.parametrize("kind", ["projects", "stats"])
def test_payload_bad_identity_refused(field, value, kind):
    if kind == "projects":
        source = project_callback()
        callback, url = source.continuations, source.spec["items"][0]["url"]
    else:
        spec = source_specs()[1]
        callback, url = continuations_for(spec, uuid4()), spec["url"]
    data = handoff(url)
    data[field] = value
    with pytest.raises((ValueError, TypeError, AttributeError)):
        list(callback(data))


@pytest.mark.parametrize(
    "field,value",
    [
        ("fetch_id", "bad"),
        ("artifact_sha", "bad"),
        ("extra", 1),
        ("parser_id", "x" * 121),
    ],
)
def test_payload_schema_rejects_malformed(field, value):
    payload = dict(
        artifact_sha="a" * 64,
        parser_id="sza0016",
        parser_version="1",
        config_digest="b" * 64,
        source_id=str(uuid4()),
        captured_at="2026-01-01T00:00:00Z",
        fetch_id=str(uuid4()),
    )
    payload[field] = value
    with pytest.raises(ValidationError):
        validate("stats", payload)


def test_payload_metadata_has_no_child():
    spec = source_specs()[0]
    callback = continuations_for(spec, uuid4())
    for ref in StatisticsAdapter(uuid4()).discover(None, spec, None):
        if not ref["item_key"].endswith(":data"):
            assert callback(handoff(ref["url"])) == []


def test_payload_direct_stats_fetch_keeps_identity():
    data = dict(kind="new_bytes", fetch_id=str(uuid4()))
    ctx = SimpleNamespace(http=SimpleNamespace(fetch=lambda *a, **kw: data))
    assert (
        StatisticsAdapter(uuid4()).fetch(ctx, {}, None)["fetch_id"] == data["fetch_id"]
    )
