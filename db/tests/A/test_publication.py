from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest

FIXTURES = Path(__file__).resolve().parents[2] / "../tests/fixtures/A"


def setup_capture(db, tmp_path, data=None):
    from railway_engine.acquisition.stats import prepare_sources, register_processor
    from railway_engine.storage import Storage

    prepare_sources(db)
    register_processor(db)
    source = db.execute(
        "SELECT id FROM raw.source WHERE source_key='ksh-statistics'"
    ).fetchone()[0]
    # Real R store, test mount marker; no filesystem or provider stand-in.
    marker = tmp_path / "README.md"
    marker.write_text("Synthetic test drive")
    raw = tmp_path / "raw"
    raw.mkdir()
    store = Storage(raw, db, mount_marker=marker)
    data = data or (FIXTURES / "national.csv").read_bytes()
    artifact = store.put(
        BytesIO(data),
        {
            "source_id": str(source),
            "artifact_class": "publisher_response",
            "durability": "original",
            "retention_class": "original",
            "run_id": None,
            "media_type": "text/csv",
        },
    )
    fetch = db.execute(
        """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
        VALUES (%s,'sza0016:data','https://www.ksh.hu/stadat_files/sza/en/sza0016.csv','{}','manual','http','new_bytes',%s) RETURNING id""",
        (source, artifact["sha256"]),
    ).fetchone()[0]
    from railway_engine.documents.publication.lineage import register_capture_inputs
    from railway_engine.acquisition.stats.parser import VERSION

    artifact["input_manifest_sha"] = register_capture_inputs(
        db,
        store,
        source_id=source,
        sha=artifact["sha256"],
        processor_key="acq.stats_parse@1",
        processor_version=VERSION,
        settings={"dataset": "sza0016", "fixture": "A"},
        code_path=__file__,
    )
    return store, source, fetch, artifact


def test_repeat_parse_no_new_reading(db, tmp_path):
    from railway_engine.acquisition.stats import parse_bytes, publish_batch

    _store, source, fetch, _artifact = setup_capture(db, tmp_path)
    batch = parse_bytes((FIXTURES / "national.csv").read_bytes(), "sza0016")
    first = publish_batch(
        db,
        batch,
        source_id=source,
        fetch_id=fetch,
        input_manifest_sha=_artifact["input_manifest_sha"],
    )
    again = publish_batch(
        db,
        batch,
        source_id=source,
        fetch_id=fetch,
        input_manifest_sha=_artifact["input_manifest_sha"],
    )
    assert first["reading_id"] == again["reading_id"]
    assert db.execute("SELECT count(*) FROM core.reading").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM stats.observation").fetchone()[0] == 50
    assert db.execute(
        "SELECT value_num,value_raw FROM stats.observation WHERE period_key='2023' AND value_num=10403"
    ).fetchone() == (10403, "10 403")
    assert (
        db.execute("SELECT count(*) FROM stats.edition_observation").fetchone()[0] == 50
    )


def test_killed_at_publication_rolls_back(db, tmp_path):
    from railway_engine.acquisition.stats import parse_bytes, publish_batch

    _store, source, fetch, _artifact = setup_capture(db, tmp_path)
    batch = parse_bytes((FIXTURES / "national.csv").read_bytes(), "sza0016")
    import json
    import subprocess
    import sys

    db.commit()
    script = """
import json,sys,signal,psycopg
from pathlib import Path
from railway_engine.acquisition.stats import parse_bytes,publish_batch
args=json.loads(sys.stdin.readline())
with psycopg.connect(args['database']) as db:
    batch=parse_bytes(Path(args['fixture']).read_bytes(),'sza0016')
    publish_batch(db,batch,source_id=args['source'],fetch_id=args['fetch'],input_manifest_sha=args['input_manifest_sha'])
    print('uncommitted',flush=True)
    signal.pause()
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        process.stdin.write(
            json.dumps(
                {
                    "database": db.info.dsn,
                    "fixture": str((FIXTURES / "national.csv").resolve()),
                    "source": str(source),
                    "fetch": str(fetch),
                    "input_manifest_sha": _artifact["input_manifest_sha"],
                }
            )
            + "\n"
        )
        process.stdin.flush()
        assert process.stdout.readline().strip() == "uncommitted"
        process.kill()
        assert process.wait(timeout=10) < 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
    assert db.execute("SELECT count(*) FROM core.reading").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM stats.observation").fetchone()[0] == 0
    assert (
        publish_batch(
            db,
            batch,
            source_id=source,
            fetch_id=fetch,
            input_manifest_sha=_artifact["input_manifest_sha"],
        )["record_count"]
        == 50
    )


def test_unknown_schema_pauses_source(db, tmp_path):
    from railway_engine.acquisition.stats import SchemaDrift, parse_capture

    store, source, fetch, _artifact = setup_capture(
        db, tmp_path, b"Changed;header\n2023;10\n"
    )
    with pytest.raises(SchemaDrift):
        parse_capture(
            db,
            store,
            source_id=source,
            fetch_id=fetch,
            dataset="sza0016",
            input_manifest_sha=_artifact["input_manifest_sha"],
            actor_context={
                "workspace_id": str(
                    db.execute(
                        "SELECT id FROM app.workspace WHERE slug='system'"
                    ).fetchone()[0]
                ),
                "user_id": None,
            },
        )
    assert db.execute(
        "SELECT paused_until>now() FROM ops.host_budget WHERE host_key='www.ksh.hu'"
    ).fetchone()[0]
    assert db.execute("SELECT count(*) FROM core.reading").fetchone()[0] == 0


def test_adapter_records_use_published_clocks_and_frozen_schema(db, tmp_path):
    import json
    from types import SimpleNamespace

    from jsonschema import Draft202012Validator, FormatChecker
    from referencing import Registry, Resource

    from railway_engine.acquisition.stats import (
        StatisticsAdapter,
    )

    store, source, _fetch, artifact = setup_capture(db, tmp_path)
    root = Path(__file__).resolve().parents[3]
    registry = Registry()
    for p in (root / "contracts/schema").glob("*.json"):
        doc = json.loads(p.read_text())
        registry = registry.with_resource(doc["$id"], Resource.from_contents(doc))
    schema = json.loads(
        (root / "contracts/schema/acquisition.schema.json").read_text()
    )["$defs"]["Record"]
    validator = Draft202012Validator(
        schema, registry=registry, format_checker=FormatChecker()
    )
    records = list(
        StatisticsAdapter(source).parse(
            SimpleNamespace(
                store=store, input_manifest_sha=artifact["input_manifest_sha"]
            ),
            artifact,
        )
    )
    assert len(records) == 50
    for record in records:
        validator.validate(record)
    reading = (
        db.execute("SELECT published_at FROM core.reading")
        .fetchone()[0]
        .isoformat()
        .replace("+00:00", "Z")
    )
    assert all(r["payload"]["record"]["recorded_at"] == reading for r in records)


def test_real_job_publication_and_retry(database, db, tmp_path, monkeypatch):
    from railway_engine.acquisition.stats import source_specs
    from railway_engine.acquisition.stats.adapter import continuations_for
    from railway_engine.acquisition.stats.jobs import stats_parse
    from railway_engine.jobs import JobContext, Jobs
    from railway_engine.jobs.worker import HandlerContext

    store, source, fetch, artifact = setup_capture(db, tmp_path)
    db.commit()
    monkeypatch.setenv("RAIL_RAW_ROOT", str(store.root))
    # Job store uses the real external marker by default. Supply the already
    # verified test store at the storage factory boundary, not a service double.
    monkeypatch.setattr(
        "railway_engine.acquisition.stats.jobs.open_store",
        lambda connection: __import__(
            "railway_engine.storage", fromlist=["Storage"]
        ).Storage(store.root, connection, mount_marker=tmp_path / "README.md"),
    )
    jobs = Jobs(database, backend="thin-ledger")
    workspace = db.execute(
        "SELECT id FROM app.workspace WHERE slug='system'"
    ).fetchone()[0]
    request = JobContext(workspace, uuid4())
    capture = db.execute(
        "SELECT captured_at FROM raw.fetch WHERE id=%s", (fetch,)
    ).fetchone()[0]
    spec = next(s for s in source_specs() if s["source_key"] == "ksh-statistics")
    payload = continuations_for(spec, source)(
        {
            "source_url": spec["url"],
            "input_manifest_sha": artifact["input_manifest_sha"],
            "artifact_sha256": artifact["sha256"],
            "captured_at": capture.isoformat(),
            "fetch_id": str(fetch),
        }
    )[0]["payload"]
    run = jobs.submit("acq.stats_parse@1", payload, "scheduled", context=request)
    claim = jobs.claim("statistics-test", lanes=["cpu"], queue_keys=["cpu"])
    assert claim is not None
    result = stats_parse(HandlerContext(jobs, claim), payload)
    assert result["record_count"] == 50
    assert jobs.wait(run["run_id"], 0, context=request)["status"] == "succeeded"
    assert (
        jobs.submit("acq.stats_parse@1", payload, "scheduled", context=request)[
            "run_id"
        ]
        == run["run_id"]
    )
    assert db.execute("SELECT count(*) FROM core.reading").fetchone()[0] == 1


@pytest.mark.parametrize(
    "async_mode,publish_failure,bad_toc",
    [
        (False, False, False),
        (True, False, False),
        (False, True, False),
        (False, False, True),
    ],
)
def test_collection_captures_metadata_and_reconciles_real_gateway(
    db, tmp_path, async_mode, publish_failure, bad_toc, monkeypatch
):
    import csv
    import io
    from contextlib import contextmanager
    from urllib.parse import urlsplit

    from railway_engine.acquisition.gateway import FetchGateway, Response
    from railway_engine.acquisition.stats import (
        prepare_sources,
        register_processor,
    )
    from railway_engine.acquisition.stats.collect import collect_slice
    from railway_engine.storage import Storage

    prepare_sources(db)
    register_processor(db)
    db.commit()
    marker = tmp_path / "README.md"
    marker.write_text("Synthetic test drive")
    raw = tmp_path / "raw"
    raw.mkdir()
    store = Storage(raw, db, mount_marker=marker)

    class Publisher:
        @contextmanager
        def request(self, url, addresses, method, headers, body, timeout):
            path = urlsplit(url).path
            media = "application/xml"
            if path.endswith("robots.txt"):
                data = b"User-agent: *\nAllow: /\n"
                media = "text/plain"
            elif path.endswith("/toc/xml"):
                data = b"<tree>"
                for name, dataset in [
                    ("annual", "rail_pa_total"),
                    ("quarterly", "rail_pa_quartal"),
                    ("../K/rail_go_total", "rail_go_total"),
                ]:
                    rows = list(csv.DictReader((FIXTURES / (name + ".csv")).open()))
                    count = sum(bool(x["OBS_VALUE"]) for x in rows) + int(bad_toc)
                    data += f"<leaf><code>{dataset}</code><values>{count}</values><lastUpdate>fixture</lastUpdate><lastModified>fixture</lastModified><dataStart>{min(x['TIME_PERIOD'] for x in rows)}</dataStart><dataEnd>{max(x['TIME_PERIOD'] for x in rows)}</dataEnd></leaf>".encode()
                data += b"</tree>"
            elif "/dataflow/" in path:
                dataset = path.split("/")[-2].upper()
                data = f'<Structure><DataStructure id="{dataset}"><Dimension id="freq"/><Dimension id="unit"/><Dimension id="geo"/><TimeDimension id="TIME_PERIOD"/></DataStructure><Codelist id="fixture"><Code id="HU"/></Codelist></Structure>'.encode()
            elif path.endswith("sza0016.csv"):
                data = (FIXTURES / "national.csv").read_bytes()
                media = "text/csv"
            elif "/async/status/" in path:
                data = b"<asyncResponse><status>AVAILABLE</status></asyncResponse>"
            elif "/async/data/" in path:
                data = (FIXTURES / "annual.csv").read_bytes()
                media = "text/csv"
            elif path.endswith("rail_pa_total") and async_mode:
                data = b"<syncResponse><queued><id>98de05ea-540a-43d3-903b-7c9e14faf808</id><status>SUBMITTED</status></queued></syncResponse>"
            elif path.endswith("rail_pa_total"):
                data = (FIXTURES / "annual.csv").read_bytes()
                media = "text/csv"
            elif path.endswith("rail_pa_quartal"):
                data = (FIXTURES / "quarterly.csv").read_bytes()
                media = "text/csv"
            elif path.endswith("rail_go_total"):
                data = (FIXTURES / "../K/rail_go_total.csv").read_bytes()
                media = "text/csv"
            else:
                raise AssertionError(url)
            yield Response(200, {"content-type": media}, io.BytesIO(data))

    gateway = FetchGateway(
        store, transport=Publisher(), resolver=lambda host, port: ["93.184.216.34"]
    )
    actor = {
        "workspace_id": str(
            db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]
        ),
        "user_id": None,
    }
    if publish_failure:
        from railway_engine.acquisition.stats import SchemaDrift
        from railway_engine.acquisition.stats.service import publish_batch

        calls = []

        def fail_second(db, batch, **kwargs):
            calls.append(batch.dataset)
            if len(calls) == 2:
                raise SchemaDrift(
                    "Synthetic conflict with an existing immutable series"
                )
            return publish_batch(db, batch, **kwargs)

        monkeypatch.setattr(
            "railway_engine.acquisition.stats.collect.publish_batch", fail_second
        )
    first = collect_slice(db, store, gateway, actor_context=actor)
    if publish_failure or bad_toc:
        assert first["ok"] is False
        assert set(first["datasets"]) == {"sza0016"}
        assert db.execute("SELECT count(*) FROM core.reading").fetchone()[0] == 1
        assert db.execute(
            "SELECT paused_until>now() FROM ops.host_budget WHERE host_key='ec.europa.eu'"
        ).fetchone()[0]
        return
    assert first["ok"] is True
    assert len(first["captures"]) == (10 if async_mode else 8)
    assert len(first["datasets"]) == 4
    assert len(first["continuations"]) == 4
    for continuation in first["continuations"]:
        payload = continuation["payload"]
        body = db.execute(
            "SELECT body FROM raw.manifest WHERE sha256=%s",
            (payload["input_manifest_sha"],),
        ).fetchone()[0]
        used = {(i["sha256"], i["role"]) for i in body["inputs"]}
        assert (payload["artifact_sha"], "data") in used
        if payload["parser_id"] != "sza0016":
            structure = next(
                c["sha256"]
                for c in first["captures"]
                if c["item_key"] == payload["parser_id"] + ":structure"
            )
            toc = next(
                c["sha256"]
                for c in first["captures"]
                if c["item_key"] == "eurostat:toc"
            )
            assert {
                (structure, "structure"),
                (structure, "codes"),
                (toc, "structure"),
            } <= used
        assert payload["fetch_id"] == str(
            db.execute(
                "SELECT id FROM raw.fetch WHERE id=%s AND artifact_sha=%s",
                (payload["fetch_id"], payload["artifact_sha"]),
            ).fetchone()[0]
        )
    assert db.execute("SELECT count(*) FROM core.reading").fetchone()[0] == 4
    assert all(x["matches"] for x in first["reconciliation"].values())
    counts = db.execute("SELECT count(*) FROM stats.observation").fetchone()[0]
    again = collect_slice(db, store, gateway, actor_context=actor)
    assert again["ok"] is True
    assert db.execute("SELECT count(*) FROM core.reading").fetchone()[0] == 4
    assert db.execute("SELECT count(*) FROM stats.observation").fetchone()[0] == counts


def test_fetch_outcome_matches_frozen_contract():
    import json
    from types import SimpleNamespace

    from jsonschema import Draft202012Validator

    from railway_engine.acquisition.stats import StatisticsAdapter

    # Public network is the only double; its outcome matches R's actual subset.
    fetch_id = str(uuid4())
    class Gateway:
        def fetch(self, ref, *, source_id):
            return {
                "kind": "new_bytes",
                "fetch_id": str(uuid4()),
                "artifact_sha": "a" * 64,
                "byte_count": 1,
                "http_status": 200,
                "headers_subset": {},
                "fetch_id": fetch_id,
            }

    outcome = StatisticsAdapter(uuid4()).fetch(
        SimpleNamespace(http=Gateway()), {"item_key": "a"}, None
    )
    root = Path(__file__).resolve().parents[3]
    schema = json.loads(
        (root / "contracts/schema/acquisition.schema.json").read_text()
    )["$defs"]["FetchOutcome"]
    Draft202012Validator(schema).validate(outcome)
    assert outcome["fetch_id"] == fetch_id


@pytest.fixture
def database():
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        yield url
