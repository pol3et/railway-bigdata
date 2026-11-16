import io
from uuid import uuid4

import pytest

from db.tests.R.test_gateway import gateway, options, ref, robots
from railway_engine.acquisition.projects import capture, publication
from railway_engine.storage import Storage


@pytest.fixture
def captured(db, tmp_path):
    marker = tmp_path / "README.md"
    marker.touch()
    root = tmp_path / "raw"
    root.mkdir()
    store = Storage(root, db, mount_marker=marker)
    source = publication.register_source(db, "ti-" + uuid4().hex, "Synthetic TI", "registry")
    return store, source


def test_gateway_returns_actual_fetch_for_repeat_and_304(captured, db):
    store, source = captured
    response = ("https://public.example/a.pdf", 200,
                {"content-type": "application/pdf", "etag": '"A"'}, b"%PDF synthetic A")
    g = gateway(store, [robots(), response, response,
                        (response[0], 304, {"etag": '"A"'}, b"")])
    outcomes = [g.fetch(ref(), **options(source)) for _ in range(3)]
    assert all(o.get("fetch_id") for o in outcomes)
    assert len({o["fetch_id"] for o in outcomes}) == 3
    assert len({o["artifact_sha"] for o in outcomes}) == 1
    for outcome in outcomes:
        details = capture._capture_details(g, source, outcome["artifact_sha"], outcome["fetch_id"])
        assert str(details["id"]) == outcome["fetch_id"]
    assert outcomes[-1]["byte_count"] == len(response[-1])


def test_capture_details_refuses_foreign_fetch(captured, db):
    store, source = captured
    g = gateway(store, [robots(), ("https://public.example/a.pdf", 200,
                                    {"content-type": "application/pdf"}, b"%PDF synthetic")])
    outcome = g.fetch(ref(), **options(source))
    with pytest.raises(ValueError):
        capture._capture_details(g, str(uuid4()), outcome["artifact_sha"], outcome["fetch_id"])


def add_capture(db, store, source, data, *, key="projects", at="2026-01-01T00:00:00Z"):
    artifact = store.put(io.BytesIO(data), dict(source_id=source, artifact_class="publisher_response",
                         durability="original", retention_class="original", run_id=None, media_type="text/csv"))
    fetch = db.execute("""INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,
        capture_kind,outcome,artifact_sha,captured_at) VALUES (%s,%s,'https://public.example/source','{}',
        'manual','http','new_bytes',%s,%s) RETURNING id""", (source,key,artifact["sha256"],at)).fetchone()["id"]
    return artifact["sha256"], str(fetch)


def test_legacy_capture_resolution_uses_unique_supplied_time(captured, db):
    from railway_engine.acquisition.projects.handlers import _resolve_capture
    store, source = captured
    sha, old = add_capture(db, store, source, b"A")
    _, latest = add_capture(db, store, source, b"A", at="2026-01-02T00:00:00Z")
    payload = dict(source_id=source, artifact_sha=sha, captured_at="2026-01-02T00:00:00Z")
    assert str(_resolve_capture(db, payload, request_key="projects")["id"]) == latest
    assert str(_resolve_capture(db, dict(payload, fetch_id=latest), request_key="projects")["id"]) == latest
    with pytest.raises(ValueError):
        _resolve_capture(db, dict(payload, fetch_id=old), request_key="projects")
    add_capture(db, store, source, b"A", at=payload["captured_at"])
    with pytest.raises(ValueError, match="AMBIGUOUS"):
        _resolve_capture(db, payload, request_key="projects")
    with pytest.raises(ValueError):
        _resolve_capture(db, dict(payload, fetch_id=latest), request_key="beneficiaries")


def test_changed_bytes_never_reuse_old_locators(captured, db):
    from B.test_projects import csv_bytes
    store, source = captured
    data = csv_bytes("projects")
    sha, fetch = add_capture(db, store, source, data)
    first = publish_csv_fixture(store, db, data, "projects", sha, source, fetch, parser_version="1")
    changed = csv_bytes("projects", LOAD_DATE="2026-11-16")
    sha2, fetch2 = add_capture(db, store, source, changed, at="2026-01-02T00:00:00Z")
    second = publish_csv_fixture(store, db, changed, "projects", sha2, source, fetch2, parser_version="1")
    assert first["edition_id"] != second["edition_id"]
    assert first["reading_id"] != second["reading_id"]
    evidence = db.execute("""SELECT DISTINCT e.artifact_sha FROM core.record r JOIN raw.evidence e
        ON e.id=r.evidence_id WHERE r.reading_id=%s""", (second["reading_id"],)).fetchall()
    assert {r["artifact_sha"] for r in evidence} == {sha2}


def test_u18_v2_correction_keeps_v1_reading(captured, db):
    from B.test_projects import csv_bytes
    store, source = captured
    data = csv_bytes("projects")
    sha, fetch = add_capture(db, store, source, data)
    first = publish_csv_fixture(store, db, data, "projects", sha, source, fetch, parser_version="1")
    second = publish_csv_fixture(store, db, data, "projects", sha, source, fetch, parser_version="2")
    assert first["edition_id"] == second["edition_id"]
    assert first["reading_id"] != second["reading_id"]
    for result, expected in [(first, "commitment"), (second, "contribution_reported")]:
        row = db.execute("""SELECT m.kind,e.artifact_sha FROM fact.money_flow m JOIN core.record r ON r.id=m.id
            JOIN raw.evidence e ON e.id=r.evidence_id WHERE r.reading_id=%s""", (result["reading_id"],)).fetchone()
        assert row == {"kind": expected, "artifact_sha": sha}


def test_reprocess_held_is_offline_and_idempotent(captured, db, tmp_path, monkeypatch):
    import json
    from B.test_projects import csv_bytes
    from railway_engine.acquisition.projects import cli
    store, source = captured
    data = csv_bytes("projects")
    sha, fetch = add_capture(db, store, source, data)
    old = publish_csv_fixture(store, db, data, "projects", sha, source, fetch, parser_version="1")
    monkeypatch.setenv("RAIL_DATABASE_URL", db.info.dsn)
    monkeypatch.setattr(cli, "Storage", lambda root, conn: Storage(root, conn, mount_marker=store.marker))
    def no_network(*args, **kwargs):
        pytest.fail("Offline reprocessing must not create a fetch gateway")
    monkeypatch.setattr(cli, "FetchGateway", no_network)
    output = tmp_path / "reprocess.json"
    args = ["--raw-root", str(store.root), "--output", str(output), "reprocess-held", "--parser-version", "2"]
    assert cli.main(args) == 0
    rows = json.loads(output.read_text())["items"]
    new = next(r["publication"] for r in rows if r["sha256"] == sha)
    assert new["reading_id"] != old["reading_id"]
    assert cli.main(args) == 0
    assert next(r["publication"] for r in json.loads(output.read_text())["items"]
                if r["sha256"] == sha)["reading_id"] == new["reading_id"]


def test_statistics_capture_selector_checks_id_time_and_request(captured, db):
    from railway_engine.acquisition.stats.jobs import _resolve_capture
    from railway_engine.jobs.worker import JobError
    store, source = captured
    sha, old = add_capture(db, store, source, b"stats", key="sza0016:data")
    _, latest = add_capture(db, store, source, b"stats", key="sza0016:data", at="2026-01-02T00:00:00Z")
    payload = dict(source_id=source, artifact_sha=sha, captured_at="2026-01-02T00:00:00Z", parser_id="sza0016")
    assert str(_resolve_capture(db, payload)[0]) == latest
    assert str(_resolve_capture(db, dict(payload, fetch_id=latest))[0]) == latest
    with pytest.raises(JobError):
        _resolve_capture(db, dict(payload, fetch_id=old))
    with pytest.raises(JobError):
        _resolve_capture(db, dict(payload, parser_id="rail_pa_total"))
    add_capture(db, store, source, b"stats", key="sza0016:data", at=payload["captured_at"])
    with pytest.raises(JobError):
        _resolve_capture(db, payload)


def test_a_b_a_reuses_content_but_binds_all_occurrences(captured, db):
    from B.test_projects import csv_bytes
    store, source = captured
    a, b = csv_bytes("projects"), csv_bytes("projects", PROJECT_EU_FUNDING="8")
    published, fetches = [], []
    for n, data in enumerate((a, b, a), 1):
        sha, fetch = add_capture(db, store, source, data, at=f"2026-01-0{n}T00:00:00Z")
        fetches.append(fetch)
        published.append(publish_csv_fixture(store, db, data, "projects", sha, source, fetch, parser_version="1"))
    assert published[0]["reading_id"] == published[2]["reading_id"]
    assert published[1]["reading_id"] != published[2]["reading_id"]
    associations = db.execute("""SELECT fetch_id FROM core.edition_capture
        WHERE edition_id IN (%s,%s)""", (published[0]["edition_id"], published[1]["edition_id"])).fetchall()
    assert {str(r["fetch_id"]) for r in associations} == set(fetches)
    assert db.execute("SELECT captured_at::text FROM core.edition WHERE id=%s",
                      (published[0]["edition_id"],)).fetchone()["captured_at"].startswith("2026-01-01")


def test_statistics_collect_passes_actual_fetch(captured, db, monkeypatch):
    from importlib import import_module
    from pathlib import Path
    from types import SimpleNamespace
    from railway_engine.acquisition.stats.service import register_processor
    collect = import_module("railway_engine.acquisition.stats.collect")
    store, source = captured
    data = Path("tests/fixtures/A/national.csv").read_bytes()
    sha, old = add_capture(db, store, source, data, key="sza0016:data")
    _, latest = add_capture(db, store, source, data, key="sza0016:data", at="2026-01-02T00:00:00Z")
    register_processor(db)
    key = db.execute("SELECT source_key FROM raw.source WHERE id=%s", (source,)).fetchone()["source_key"]
    monkeypatch.setattr(collect, "source_specs", lambda: [{"source_key": key}])
    monkeypatch.setattr(collect.StatisticsAdapter, "discover", lambda *args: iter([
        dict(item_key="sza0016:data", url="https://public.example/source", method="GET", params={})]))
    gateway = SimpleNamespace(fetch=lambda *args, **kwargs: dict(kind="unchanged_hash", artifact_sha=sha,
                                                                fetch_id=latest, byte_count=len(data)))
    actor = {"workspace_id": str(store.scalar("SELECT id FROM app.workspace WHERE slug='system'")), "user_id": None}
    manifest = collect.collect_slice(db, store, gateway, actor_context=actor)
    assert manifest["ok"], manifest["failures"]
    assert manifest["captures"][0]["fetch_id"] == latest != old
    edition = db.execute("SELECT first_fetch_id FROM core.edition WHERE id=(SELECT edition_id FROM core.reading WHERE id=%s)",
                         (manifest["datasets"]["sza0016"]["reading_id"],)).fetchone()
    assert str(edition["first_fetch_id"]) == latest

def publish_csv_fixture(store, db, data, kind, sha, source, fetch, *, parser_version):
    from railway_engine.documents.publication.lineage import register_capture_inputs

    with db.transaction():
        pin = register_capture_inputs(
            db,
            store,
            source_id=source,
            sha=sha,
            processor_key="acq.projects_parse@1",
            processor_version=parser_version,
            settings={"fixture": "TI", "kind": kind, "parser_version": parser_version},
            code_path=__file__,
        )
        return publication.publish_csv(
            db,
            data,
            kind,
            sha,
            source,
            fetch,
            parser_version=parser_version,
            input_manifest_sha=pin,
        )
