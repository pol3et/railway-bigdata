"""Real queue, gateway and publication; synthetic HTTP only."""

import io
import json
import os
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from B.test_projects import csv_bytes
from psycopg.rows import dict_row

from railway_engine.acquisition.gateway import FetchGateway, handlers
from railway_engine.acquisition.gateway.http import Response
from railway_engine.acquisition.projects import (
    adapter,
    publication,
    registry,
)
from railway_engine.acquisition.projects import (
    handlers as project_handlers,
)
from railway_engine.jobs import JobContext, Jobs
from railway_engine.jobs.registry import handler_for, load_manifests
from railway_engine.jobs.runner import LeaseLost
from railway_engine.jobs.worker import HandlerContext
from railway_engine.storage import Storage

ROOT = Path(__file__).resolve().parents[3]


class Transport:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    @contextmanager
    def request(self, url, addresses, method, headers, body, timeout):
        self.calls.append(url)
        if url.endswith("/robots.txt"):
            yield Response(
                200,
                {"content-type": "text/plain"},
                io.BytesIO(b"User-agent: *\nAllow: /"),
            )
        else:
            status, data = next(self.responses)
            yield Response(
                status,
                {"content-type": "text/csv", "etag": '"synthetic"'},
                io.BytesIO(data),
            )


@pytest.fixture
def chain(db, tmp_path, monkeypatch):
    source = publication.register_source(
        db, "pv-" + uuid4().hex, "Synthetic PV", "registry"
    )
    adapter.register(source)
    item = next(
        i
        for i in handlers.source_for(source).adapter.discover(
            None, handlers.source_for(source).spec, None
        )
        if i["item_key"] == "projects"
    )
    marker = Path.home() / "railway-data/README.md"
    assert marker.is_file(), "External drive required"
    raw = Path.home() / "railway-data" / ("pv-" + uuid4().hex)
    raw.mkdir(parents=True)
    monkeypatch.setenv("RAIL_RAW_ROOT", str(raw))
    jobs = Jobs(db.info.dsn)
    jobs.install_transport()
    registry.install(db)
    load_manifests(
        jobs,
        [
            ROOT / "src/railway_engine/acquisition/gateway/processors.json",
            ROOT / "src/railway_engine/acquisition/stats/processors.json",
        ],
    )
    ctx = JobContext(
        workspace_id=db.execute(
            "SELECT id FROM app.workspace WHERE slug='system'"
        ).fetchone()["id"],
        request_id=uuid4(),
    )

    def run(responses, windows=None, parse=True, before=None, concurrent=False):
        transport = Transport(responses)

        def make(_ctx):
            connection = psycopg.connect(
                db.info.dsn, autocommit=True, row_factory=dict_row
            )
            return FetchGateway(
                Storage(raw, connection, mount_marker=marker),
                transport=transport,
                resolver=lambda h, p: ["93.184.216.34"],
            )

        monkeypatch.setattr(handlers, "make_gateway", make)
        monkeypatch.setattr(project_handlers, "make_gateway", make)
        results = []

        def fetch_one(window):
            payload = dict(
                source_id=source,
                item=item,
                window=str(window),
                artifact_class="publisher_response",
            )
            jobs.submit("acq.fetch@1", payload, "scheduled", context=ctx)
            claim = jobs.claim("PV", lanes=["net"], queue_keys=["net"])
            if before:
                before(claim)
            result = handler_for(claim.processor)(HandlerContext(jobs, claim), payload)
            if parse:
                settle()
            return result

        if concurrent:
            from concurrent.futures import ThreadPoolExecutor
            from threading import Barrier

            barrier = Barrier(2)
            before = lambda claim: barrier.wait(timeout=10)
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(fetch_one, windows or range(len(responses))))
        else:
            results = [fetch_one(window) for window in windows or range(len(responses))]
        return results

    def settle():
        while claim := jobs.claim(
            "PV-parse", lanes=["cpu"], queue_keys=["acq.projects_parse", "cpu"]
        ):
            handler_for(claim.processor)(
                HandlerContext(jobs, claim), claim.run["payload"]
            )

    yield dict(
        run=run,
        settle=settle,
        jobs=jobs,
        source=source,
        item=item,
        context=ctx,
        raw=raw,
        marker=marker,
    )
    import shutil

    shutil.rmtree(raw)


def test_flow_fetch_uses_inserted_id(chain, db):
    results = chain["run"]([(200, csv_bytes("projects"))] * 2, parse=False)
    assert results[0]["fetch_id"] != results[1]["fetch_id"]
    for result in results:
        capture = db.execute(
            "SELECT * FROM raw.fetch WHERE id=%s", (result["fetch_id"],)
        ).fetchone()
        assert result["handoff"]["captured_at"] == capture["captured_at"].isoformat()
        assert "fetch_id" not in result["handoff"]
    child = db.execute(
        "SELECT payload FROM ops.run WHERE processor_key='acq.projects_parse@1'"
    ).fetchone()["payload"]
    assert child["fetch_id"] == results[0]["fetch_id"]
    assert child["parser_version"] == "2"


@pytest.mark.parametrize("pending", [False, True])
def test_flow_duplicate_occurrences(chain, db, pending):
    results = chain["run"]([(200, csv_bytes("projects"))] * 2, parse=not pending)
    chain["settle"]()
    assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 1
    associations = db.execute("SELECT fetch_id FROM core.edition_capture").fetchall()
    assert {str(r["fetch_id"]) for r in associations} == {
        r["fetch_id"] for r in results
    }
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.projects_parse@1'"
        ).fetchone()["n"]
        == 1
    )


@pytest.mark.parametrize(
    "mode", ["missing", "null", "malformed", "foreign", "request", "hash", "run"]
)
def test_flow_invalid_capture_has_no_children(chain, db, monkeypatch, mode):
    original = FetchGateway.fetch

    def corrupt(self, *a, **kw):
        publish = kw["_publish"]

        def wrapped(write):
            def changed(connection):
                result = write(connection)
                if mode == "missing":
                    result.pop("fetch_id")
                elif mode == "null":
                    result["fetch_id"] = None
                elif mode == "malformed":
                    result["fetch_id"] = "bad"
                elif mode == "foreign":
                    result["fetch_id"] = str(uuid4())
                elif mode == "hash":
                    result["artifact_sha"] = "a" * 64
                else:
                    # Deliberately corrupt this synthetic row as the test administrator;
                    # production publication now correctly enters the acquisition role.
                    connection.execute("SET LOCAL ROLE data_owner")
                    connection.execute(
                        "ALTER TABLE raw.fetch DISABLE TRIGGER reject_change"
                    )
                    field = "request_key" if mode == "request" else "run_id"
                    value = "wrong" if mode == "request" else None
                    connection.execute(
                        f"UPDATE raw.fetch SET {field}=%s WHERE id=%s",
                        (value, result["fetch_id"]),
                    )
                    connection.execute(
                        "ALTER TABLE raw.fetch ENABLE TRIGGER reject_change"
                    )
                    connection.execute("SET LOCAL ROLE acq_writer")
                return result

            return publish(changed)

        kw["_publish"] = wrapped
        return original(self, *a, **kw)

    monkeypatch.setattr(FetchGateway, "fetch", corrupt)
    with pytest.raises(Exception, match="CAPTURE_NOT_REGISTERED"):
        chain["run"]([(200, csv_bytes("projects"))], parse=False)
    assert (
        db.execute(
            "SELECT count(*) AS n FROM raw.fetch WHERE request_key='projects'"
        ).fetchone()["n"]
        == 0
    )
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.projects_parse@1'"
        ).fetchone()["n"]
        == 0
    )


@pytest.mark.parametrize("mode", ["cancel", "expiry", "commit"])
def test_flow_publication_fence(chain, db, monkeypatch, mode):
    def before(claim):
        if mode == "cancel":
            chain["jobs"].cancel(claim.run["id"], context=chain["context"])
        elif mode == "expiry":
            db.execute(
                "UPDATE ops.run SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE id=%s",
                (claim.run["id"],),
            )
        else:

            def fail(*a, **kw):
                raise RuntimeError("interrupted commit")

            monkeypatch.setattr(chain["jobs"], "complete", fail)

    with pytest.raises(RuntimeError if mode == "commit" else LeaseLost):
        chain["run"]([(200, csv_bytes("projects"))], parse=False, before=before)
    assert (
        db.execute(
            "SELECT count(*) AS n FROM raw.fetch WHERE request_key='projects'"
        ).fetchone()["n"]
        == 0
    )
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.projects_parse@1'"
        ).fetchone()["n"]
        == 0
    )


@pytest.mark.parametrize(
    "status,code",
    [(429, "RATE_LIMITED"), (503, "RATE_LIMITED"), (500, "HTTP_SERVER_ERROR")],
)
def test_flow_provider_failure(chain, db, status, code):
    from railway_engine.jobs.worker import JobError

    with pytest.raises(JobError) as error:
        chain["run"]([(status, b"")], parse=False)
    assert error.value.code == code
    assert (
        code
        in next(
            m
            for m in json.loads(
                (
                    ROOT / "src/railway_engine/acquisition/gateway/processors.json"
                ).read_text()
            )
            if m["processor_key"] == "acq.fetch@1"
        )["retryable_errors"]
    )
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.projects_parse@1'"
        ).fetchone()["n"]
        == 0
    )


def test_flow_gone_no_child(chain, db):
    result = chain["run"]([(410, b"")], parse=False)[0]
    assert result["kind"] == "gone" and result["handoff"] is None
    assert not result.get("fetch_id")
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.projects_parse@1'"
        ).fetchone()["n"]
        == 0
    )


def test_flow_byte_adapter_refuses_ambiguous_capture(db, tmp_path):
    from types import SimpleNamespace

    from TI.test_captures import add_capture

    from railway_engine.acquisition.stats.adapter import StatisticsAdapter
    from railway_engine.acquisition.stats.service import register_processor

    register_processor(db)
    source = publication.register_source(
        db, "pv-stats-" + uuid4().hex, "Synthetic PV", "statistical"
    )
    marker = tmp_path / "README.md"
    marker.touch()
    raw = tmp_path / "raw"
    raw.mkdir()
    store = Storage(raw, db, mount_marker=marker)
    data = (ROOT / "tests/fixtures/A/national.csv").read_bytes()
    sha, _ = add_capture(db, store, source, data, key="sza0016:data")
    adapter = StatisticsAdapter(source)
    from railway_engine.documents.publication.lineage import register_capture_inputs

    pin = register_capture_inputs(
        db,
        store,
        source_id=source,
        sha=sha,
        processor_key="acq.stats_parse@1",
        processor_version="1",
        code_path=__file__,
        settings={"fixture": "PV byte adapter", "dataset": "sza0016"},
    )
    context = SimpleNamespace(store=store, input_manifest_sha=pin)
    assert list(adapter.parse(context, {"sha256": sha}))
    add_capture(db, store, source, data, key="sza0016:data")
    with pytest.raises(ValueError, match="CAPTURE_AMBIGUOUS"):
        list(adapter.parse(context, {"sha256": sha}))


def test_system_capture_history(chain, db, monkeypatch):
    """Synthetic A,A,B,A,304 through registered fetch/parse handlers."""
    from railway_engine.acquisition.stats.adapter import (
        StatisticsAdapter,
        continuations_for,
    )
    from railway_engine.acquisition.stats.service import source_specs

    provider_calls = []
    from railway_engine.acquisition.gateway.http import SafeTransport

    def no_network(*a, **kw):
        provider_calls.append("unexpected")
        raise AssertionError("No live provider calls permitted")

    monkeypatch.setattr(SafeTransport, "request", no_network)
    a = csv_bytes("projects")
    first = chain["run"]([(200, a)], windows=["project-0"], parse=False)[0]
    from railway_engine.documents.publication.lineage import register_capture_inputs

    store = Storage(chain["raw"], db, mount_marker=chain["marker"])
    legacy_pin = register_capture_inputs(
        db,
        store,
        source_id=chain["source"],
        sha=first["artifact_sha"],
        processor_key="acq.projects_parse@1",
        processor_version="1",
        code_path=publication.__file__,
        settings={"parser": "cinea_csv@1", "kind": "projects"},
    )
    legacy = publication.publish_csv(
        db,
        a,
        "projects",
        first["artifact_sha"],
        chain["source"],
        first["fetch_id"],
        parser_version="1",
        input_manifest_sha=legacy_pin,
    )
    chain["settle"]()
    projects = [first] + chain["run"](
        [
            (200, a),
            (200, csv_bytes("projects", PROJECT_EU_FUNDING="8")),
            (200, a),
            (304, b""),
        ],
        windows=["project-1", "project-2", "project-3", "project-4"],
    )
    assert len({r["fetch_id"] for r in projects}) == 5
    assert len({r["artifact_sha"] for r in projects}) == 2
    original = handlers.source_for(chain["source"])
    participant = next(
        i
        for i in original.adapter.discover(None, original.spec, None)
        if i["item_key"] == "beneficiaries"
    )
    chain["item"].clear()
    chain["item"].update(participant)
    participants = chain["run"](
        [(200, csv_bytes("beneficiaries"))], windows=["participant"]
    )
    spec = source_specs()[1]
    stats = StatisticsAdapter(chain["source"])
    handlers.register_source(
        chain["source"],
        stats,
        spec,
        # The fixture collector explicitly supplies its completed group after capture.
        continuations=lambda handoff: [],
    )
    chain["item"].clear()
    chain["item"].update(next(stats.discover(None, spec, None)))
    national = (ROOT / "tests/fixtures/A/national.csv").read_bytes()
    revised = national.replace(b"161,7", b"162,7", 1)
    statistics = []
    for n, response in enumerate(
        [(200, national), (200, national), (200, revised), (200, national), (304, b"")]
    ):
        result = chain["run"]([response], windows=["stats-" + str(n)])[0]
        pin = register_capture_inputs(
            db,
            store,
            source_id=chain["source"],
            sha=result["artifact_sha"],
            processor_key="acq.stats_parse@1",
            processor_version="1",
            code_path=__file__,
            settings={"fixture": "PV collected national group", "dataset": "sza0016"},
        )
        grouped = result["handoff"] | dict(
            fetch_id=result["fetch_id"], input_manifest_sha=pin
        )
        for child in continuations_for(spec, chain["source"])(grouped):
            parent = db.execute(
                "SELECT run_id FROM raw.fetch WHERE id=%s", (result["fetch_id"],)
            ).fetchone()["run_id"]
            chain["jobs"].submit(
                child["processor_key"],
                child["payload"],
                "scheduled",
                parent_run_id=parent,
                context=chain["context"],
            )
        chain["settle"]()
        statistics.append(result)
    # A new connection proves committed state, not transaction-local objects.
    with psycopg.connect(db.info.dsn, autocommit=True, row_factory=dict_row) as read:
        captures = read.execute(
            """SELECT f.id AS fetch_id,f.captured_at,f.artifact_sha,f.request_key,
            ec.edition_id,e.captured_at AS edition_captured_at,rd.id AS reading_id,rd.processor_version
            FROM raw.fetch f JOIN core.edition_capture ec ON ec.fetch_id=f.id
            JOIN core.edition e ON e.id=ec.edition_id JOIN core.reading rd ON rd.edition_id=e.id
            WHERE f.source_id=%s ORDER BY f.captured_at,rd.processor_version""",
            (chain["source"],),
        ).fetchall()
        payloads = read.execute(
            "SELECT processor_key,payload,result FROM ops.run WHERE processor_key IN ('acq.projects_parse@1','acq.stats_parse@1') ORDER BY queued_at"
        ).fetchall()
        cutoffs = []
        for result, expected in zip(
            projects, ["57176627", "57176627", "8", "57176627", "57176627"]
        ):
            at = next(
                c["captured_at"]
                for c in captures
                if str(c["fetch_id"]) == result["fetch_id"]
            )
            money = read.execute(
                """SELECT m.amount,m.amount_raw,r.reading_id FROM core.records_at(%s,clock_timestamp(),'money_flow') r
                JOIN fact.money_flow m ON m.id=r.id WHERE m.qualifiers->>'grain'='project'""",
                (at,),
            ).fetchall()
            assert len(money) == 1 and money[0]["amount"] == int(expected)
            cutoffs.append(
                dict(
                    source_as_of=at,
                    amount=money[0]["amount"],
                    reading_id=money[0]["reading_id"],
                )
            )
        assert (
            cutoffs[0]["reading_id"]
            == cutoffs[1]["reading_id"]
            == cutoffs[3]["reading_id"]
            == cutoffs[4]["reading_id"]
        )
        stats_cutoffs = []
        for result, expected in zip(
            statistics, ["161,7", "161,7", "162,7", "161,7", "161,7"]
        ):
            at = next(
                c["captured_at"]
                for c in captures
                if str(c["fetch_id"]) == result["fetch_id"]
            )
            rows = read.execute(
                """SELECT o.value_raw,o.value_num,x.reading_id,x.fetch_id
                FROM agent_v.observation_occurrences(%s,clock_timestamp()) x
                JOIN stats.observation o ON o.id=x.record_id
                WHERE o.period_key='2001' AND o.value_raw IN ('161,7','162,7')""",
                (at,),
            ).fetchall()
            assert len(rows) == 1 and rows[0]["value_raw"] == expected
            assert str(rows[0]["fetch_id"]) == result["fetch_id"]
            stats_cutoffs.append(dict(source_as_of=at, **rows[0]))
        assert (
            stats_cutoffs[0]["reading_id"]
            == stats_cutoffs[1]["reading_id"]
            == stats_cutoffs[3]["reading_id"]
            == stats_cutoffs[4]["reading_id"]
        )
        first_rows = [r for r in captures if str(r["fetch_id"]) == first["fetch_id"]]
        assert {r["processor_version"] for r in first_rows} == {"1", "2"}
        assert all(
            r["edition_captured_at"] == first_rows[0]["captured_at"]
            for r in captures
            if r["edition_id"] == first_rows[0]["edition_id"]
        )
        assert (
            read.execute(
                "SELECT status FROM core.reading WHERE id=%s", (legacy["reading_id"],)
            ).fetchone()["status"]
            == "published"
        )
        read.execute("SET ROLE rail_record_reader")
        money = read.execute(
            "SELECT kind,amount,amount_raw,currency,currency_source,qualifiers,price_basis,vat_basis FROM agent_v.money_flows"
        ).fetchall()
        assert len(money) == 2
        assert {r["qualifiers"]["grain"] for r in money} == {"project", "participant"}
        assert {r["qualifiers"]["scope"] for r in money} == {
            "PROJECT_EU_FUNDING",
            "EU_CONTRIBUTION",
        }
        for row in money:
            assert row["kind"] == "contribution_reported"
            assert row["amount_raw"] == "57176627"
            assert (row["currency"], row["currency_source"]) == (
                "EUR",
                "programme_rule",
            )
        read.execute("RESET ROLE")
        read.execute("SET ROLE admin_ro")
        assert (
            read.execute("SELECT count(*) AS n FROM core.edition_capture").fetchone()[
                "n"
            ]
            == 11
        )
    assert provider_calls == []
    evidence = os.environ.get("RAIL_PV_EVIDENCE_DIR")
    if evidence:
        meta = dict(
            synthetic=True,
            commit=os.environ.get("RAIL_PV_COMMIT", "working-tree"),
            contract_digest=json.loads((ROOT / "contracts/digest.json").read_text())[
                "contract_digest"
            ],
            provider_calls=0,
        )
        for name, value in [
            (
                "capture-chain",
                dict(
                    meta,
                    captures=captures,
                    parse_jobs=payloads,
                    source_as_of=cutoffs,
                    statistics_as_of=stats_cutoffs,
                ),
            ),
            ("money-readback", dict(meta, rows=money)),
            (
                "system-summary",
                dict(
                    meta,
                    project_fetches=[r["fetch_id"] for r in projects],
                    participant_fetches=[r["fetch_id"] for r in participants],
                    statistics_fetches=[r["fetch_id"] for r in statistics],
                    legacy_reading_id=legacy["reading_id"],
                ),
            ),
        ]:
            (Path(evidence) / (name + ".json")).write_text(
                json.dumps(value, indent=2, default=str) + "\n"
            )


def test_flow_concurrent_fetches(chain, db):
    results = chain["run"](
        [(200, csv_bytes("projects"))] * 2, parse=False, concurrent=True
    )
    chain["settle"]()
    assert len({r["fetch_id"] for r in results}) == 2
    assert (
        db.execute("SELECT count(*) AS n FROM core.edition_capture").fetchone()["n"]
        == 2
    )
    assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 1
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.projects_parse@1'"
        ).fetchone()["n"]
        == 1
    )


def test_flow_reader_cannot_publish(db):
    with db.transaction():
        db.execute("SET LOCAL ROLE rail_record_reader")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("SELECT core.publish_reading_json(%s,'[]'::json)", (uuid4(),))


@pytest.mark.parametrize("kind", ["projects", "beneficiaries", "locations"])
def test_flow_empty_and_malformed_csv(kind):
    from railway_engine.acquisition.projects.portfolio import SchemaDrift, parse_csv

    data = csv_bytes(kind)
    header = data.splitlines(keepends=True)[0]
    assert list(parse_csv(header, kind, "a" * 64, str(uuid4()))) == []
    with pytest.raises(SchemaDrift):
        list(parse_csv(b"bad,header\n", kind, "a" * 64, str(uuid4())))


@pytest.mark.parametrize("mode", ["timeout", "oversized", "truncated"])
def test_flow_transport_failure_no_child(chain, db, monkeypatch, mode):
    from railway_engine.acquisition.gateway.http import FetchError

    original = Transport.request

    @contextmanager
    def broken(self, url, *a, **kw):
        if url.endswith("/robots.txt"):
            with original(self, url, *a, **kw) as response:
                yield response
        elif mode == "timeout":
            raise FetchError("TIMEOUT")
        elif mode == "oversized":
            yield Response(
                200,
                {"content-type": "text/csv", "content-length": "999999999999"},
                io.BytesIO(b"x"),
            )
        else:
            yield Response(
                200,
                {"content-type": "text/csv", "content-length": "1000"},
                io.BytesIO(b"x"),
            )

    monkeypatch.setattr(Transport, "request", broken)
    with pytest.raises(
        Exception,
        match={
            "timeout": "TIMEOUT",
            "oversized": "TOO_LARGE",
            "truncated": "TRUNCATED",
        }[mode],
    ):
        chain["run"]([(200, b"x")], parse=False)
    assert (
        db.execute(
            "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.projects_parse@1'"
        ).fetchone()["n"]
        == 0
    )


@pytest.mark.parametrize(
    "kind,field",
    [("projects", "PROJECT_EU_FUNDING"), ("beneficiaries", "EU_CONTRIBUTION")],
)
def test_flow_missing_amount_never_becomes_zero(kind, field):
    from railway_engine.acquisition.projects.portfolio import parse_csv

    rows = list(parse_csv(csv_bytes(kind, **{field: ""}), kind, "a" * 64, str(uuid4())))
    assert not [r for r in rows if r.table == "fact.money_flow"]
    assert rows


def test_flow_parser_version_three_refused():
    from railway_engine.acquisition.projects.portfolio import parse_csv

    with pytest.raises(ValueError, match="Unsupported CINEA parser version"):
        list(
            parse_csv(
                csv_bytes("projects"),
                "projects",
                "a" * 64,
                str(uuid4()),
                parser_version="3",
            )
        )


def test_flow_changed_row_order_has_new_evidence(chain, db):
    first = csv_bytes("projects")
    other = csv_bytes(
        "projects", PROJECT_NUMBER="synthetic-second", PROJECT_EU_FUNDING="8"
    )
    header, row = first.splitlines(keepends=True)
    row2 = other.splitlines(keepends=True)[1]
    results = chain["run"]([(200, header + row + row2), (200, header + row2 + row)])
    assert results[0]["artifact_sha"] != results[1]["artifact_sha"]
    for result in results:
        rows = db.execute(
            """SELECT DISTINCT ev.artifact_sha,rd.id FROM core.edition_capture ec
            JOIN core.reading rd ON rd.edition_id=ec.edition_id
            JOIN core.record r ON r.reading_id=rd.id JOIN raw.evidence ev ON ev.id=r.evidence_id
            WHERE ec.fetch_id=%s""",
            (result["fetch_id"],),
        ).fetchall()
        assert {r["artifact_sha"] for r in rows} == {result["artifact_sha"]}


def test_flow_partial_capture_does_not_withdraw(chain, db):
    chain["run"](
        [
            (200, csv_bytes("projects")),
            (200, csv_bytes("projects", PROJECT_EU_FUNDING="")),
        ]
    )
    rows = db.execute("SELECT amount,amount_raw FROM agent_v.money_flows").fetchall()
    assert len(rows) == 1 and rows[0]["amount_raw"] == "57176627"
    assert (
        db.execute(
            "SELECT count(*) AS n FROM core.record WHERE state='withdrawn'"
        ).fetchone()["n"]
        == 0
    )
