"""Retained public extracts with explicitly synthetic, complete metadata."""

from pathlib import Path
import hashlib
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests/fixtures/A"


def fixture_inputs(dataset="rail_pa_total", *, revision=False):
    from railway_engine.acquisition.stats.parser import parse_bytes

    filename = {
        "rail_pa_total": "annual.csv",
        "rail_pa_quartal": "quarterly.csv",
        "sza0016": "national.csv",
    }[dataset]
    data = (FIXTURES / filename).read_bytes()
    if revision:
        data = data.replace(b",10263,", b",10264,", 1)
    batch = parse_bytes(data, dataset)
    if dataset == "sza0016":
        return {"data": data}
    structure = ET.Element(
        "Structure", fixture="synthetic BG metadata; not a publisher capture"
    )
    dsd = ET.SubElement(structure, "DataStructure", id=dataset.upper())
    for dim in ("freq", "unit", "geo"):
        dimension = ET.SubElement(dsd, "Dimension", id=dim)
        representation = ET.SubElement(dimension, "LocalRepresentation")
        enumeration = ET.SubElement(representation, "Enumeration")
        ET.SubElement(
            enumeration,
            "Ref",
            id="CL_" + dim.upper(),
            agencyID="ESTAT",
            version="1.0",
            **{"class": "Codelist"},
        )
        codes = ET.SubElement(
            structure,
            "Codelist",
            id="CL_" + dim.upper(),
            agencyID="ESTAT",
            version="1.0",
        )
        for code in sorted({c.dimensions[dim] for c in batch.cells}):
            ET.SubElement(codes, "Code", id=code)
    ET.SubElement(dsd, "TimeDimension", id="TIME_PERIOD")
    toc = ET.Element("leaf", fixture="synthetic BG count for retained extract")
    for key, value in {
        "code": dataset,
        "values": batch.counters["source_values"],
        "lastUpdate": "2026-11-16",
        "lastModified": "2026-11-16",
        "dataStart": min(c.period for c in batch.cells),
        "dataEnd": max(c.period for c in batch.cells),
    }.items():
        ET.SubElement(toc, key).text = str(value)
    return {"data": data, "toc": ET.tostring(toc), "structure": ET.tostring(structure)}


def hashes(inputs):
    return {role: hashlib.sha256(body).hexdigest() for role, body in inputs.items()}


def setup_jobs(db):
    from uuid import uuid4
    from railway_engine.jobs import Jobs, JobContext
    from railway_engine.jobs.registry import load_manifests
    from railway_engine.acquisition.stats.service import prepare_sources, source_specs

    jobs = Jobs(db.info.dsn, backend="thin-ledger")
    jobs.install_transport()
    load_manifests(
        jobs,
        [
            ROOT / "src/railway_engine/acquisition/gateway/processors.json",
            ROOT / "src/railway_engine/acquisition/stats/processors.json",
        ],
    )
    prepare_sources(db)
    ctx = JobContext(
        workspace_id=db.execute(
            "SELECT id FROM app.workspace WHERE slug='system'"
        ).fetchone()["id"],
        request_id=uuid4(),
    )
    spec = source_specs()[0]
    return jobs, ctx, spec


def discovery(setup, window="BG-window"):
    jobs, context, spec = setup
    payload = {"source_id": spec["source_id"], "window": window}
    jobs.submit("acq.discover@1", payload, "scheduled", context=context)
    return jobs.claim("BG", lanes=["net"], queue_keys=["net"]), payload


class Chain:
    """Real queued flow and scoped worker capabilities; HTTP alone is replayed."""

    def __init__(self, db, raw, marker, spec=None):
        import os
        from psycopg.conninfo import make_conninfo
        from railway_engine.jobs import Jobs
        from railway_engine.acquisition.stats.adapter import (
            StatisticsAdapter,
            continuations_for,
        )
        from railway_engine.acquisition.stats.grouping import StatisticsGrouping
        from railway_engine.acquisition.gateway import handlers

        jobs, self.context, default = setup_jobs(db)
        self.db, self.raw, self.marker = db, raw, marker
        self.admin_jobs = jobs
        self.byte_cap = 32_000_000
        self.spec = spec or default
        self.source = self.spec["source_id"]
        self.grouping = StatisticsGrouping(self.spec, self.source)
        self.adapter = StatisticsAdapter(self.source)
        handlers.register_source(
            self.source,
            self.adapter,
            self.spec,
            continuations=continuations_for(self.spec, self.source),
            grouping=self.grouping,
        )
        self.jobs = Jobs(
            make_conninfo(db.info.dsn, options="-c role=rail_worker_acq"),
            backend="thin-ledger",
        )
        jobs.register_job(
            "stats_refresh",
            "BG-" + self.source,
            "acq.discover@1",
            {"source_id": self.source, "window": "default"},
        )
        self.responses, self.calls = {}, []

    def start(self, window):
        from railway_engine.jobs import JobContext
        from railway_engine.jobs.worker import HandlerContext
        from railway_engine.acquisition.gateway import handlers
        from uuid import uuid4

        self.window = window
        self.context = JobContext(
            workspace_id=self.context.workspace_id, request_id=uuid4()
        )
        self.root = self.jobs.launch(
            "stats_refresh",
            "BG-" + self.source,
            {"window": window},
            trigger="scheduled",
            context=self.context,
        )
        claim = self.jobs.claim("BG-discover", lanes=["net"], queue_keys=["net"])
        assert claim is not None
        handlers.discover(HandlerContext(self.jobs, claim), claim.run["payload"])
        return self.root

    def gateway(self, ctx):
        import psycopg
        from psycopg.rows import dict_row
        from railway_engine.storage import Storage
        from railway_engine.acquisition.gateway import FetchGateway

        connection = psycopg.connect(
            self.jobs.dsn, autocommit=True, row_factory=dict_row
        )
        return FetchGateway(
            Storage(self.raw, connection, mount_marker=self.marker),
            transport=self,
            resolver=lambda h, p: ["93.184.216.34"],
            byte_cap=self.byte_cap,
        )

    def request(self, url, addresses, method, headers, body, timeout):
        import io
        from contextlib import contextmanager
        from railway_engine.acquisition.gateway.http import Response

        @contextmanager
        def response():
            self.calls.append(url)
            if url.endswith("/robots.txt"):
                yield Response(
                    200,
                    {"content-type": "text/plain"},
                    io.BytesIO(b"User-agent: *\nAllow: /"),
                )
            else:
                key = next(
                    k
                    for k, ref in self.grouping.expected.items()
                    if url.split("?")[0] == ref["url"]
                )
                status, data = self.responses[key]
                media = self.grouping.expected[key]["expected_media"]
                yield Response(
                    status,
                    {"content-type": media, "etag": '"BG-fixture"', "retry-after": "0"},
                    io.BytesIO(data),
                )

        return response()

    def claim(self, key):
        self.db.execute(
            "UPDATE ops.run SET run_after=CASE WHEN payload#>>'{item,item_key}'=%s THEN clock_timestamp() ELSE clock_timestamp()+interval '1 day' END WHERE status='queued' AND processor_key='acq.fetch@1'",
            (key,),
        )
        claim = self.jobs.claim("BG-fetch", lanes=["net"], queue_keys=["net"])
        assert claim and claim.run["payload"]["item"]["item_key"] == key
        return claim

    def fetch(self, key, body=b"", *, status=200, before=None):
        from unittest.mock import patch
        from railway_engine.acquisition.gateway import handlers
        from railway_engine.jobs.worker import HandlerContext

        self.responses[key] = status, body
        claim = self.claim(key)
        if before:
            before(claim)
        with patch.object(handlers, "make_gateway", self.gateway):
            return handlers.fetch(
                HandlerContext(self.jobs, claim), claim.run["payload"]
            )

    def settle(self):
        from railway_engine.jobs.registry import handler_for
        from railway_engine.jobs.worker import HandlerContext

        while claim := self.jobs.claim(
            "BG-parse", lanes=["cpu"], queue_keys=["acq.stats_parse", "cpu"]
        ):
            with parser_role_adapter():
                handler_for(claim.processor)(
                    HandlerContext(self.jobs, claim), claim.run["payload"]
                )

    def group(self, dataset="rail_pa_total"):
        return self.db.execute(
            'SELECT * FROM acq.stats_input_group WHERE source_id=%s AND "window"=%s AND dataset=%s',
            (self.source, self.window, dataset),
        ).fetchone()

    def finish(
        self, inputs=None, order=("data", "toc", "structure"), dataset="rail_pa_total"
    ):
        inputs = inputs or fixture_inputs(dataset)
        out = {}
        for role in order:
            key = "eurostat:toc" if role == "toc" else dataset + ":" + role
            out[role] = self.fetch(key, inputs[role])
        self.settle()
        return out


def visible(db, *, at=None):
    return db.execute(
        """SELECT o.period_key,o.value_num,x.reading_id,x.fetch_id,o.id, s.dimensions
        FROM agent_v.observation_occurrences(coalesce(%s::timestamptz,clock_timestamp()),clock_timestamp()) x
        JOIN stats.observation o ON o.id=x.record_id JOIN stats.series s ON s.id=o.series_id
        WHERE (s.dimensions->>'geo',o.period_key) IN (('AT','2010'),('HU','2014'))
        AND s.dimensions->>'unit'='MIO_PKM' ORDER BY s.dimensions->>'geo' """,
        (at,),
    ).fetchall()


def freeze(db):
    from uuid import uuid4
    from psycopg.types.json import Jsonb
    from railway_engine.db.serving import ServingStore

    now = db.execute("SELECT clock_timestamp() AS now").fetchone()["now"].isoformat()
    c = dict(
        workspace_id=str(
            db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[
                "id"
            ]
        ),
        user_id=str(
            db.execute(
                "SELECT id FROM app.user_account WHERE display_name='Project owner'"
            ).fetchone()["id"]
        ),
        source_asof=now,
        system_asof=now,
        idempotency_key=str(uuid4()),
        origin="chat",
    )
    import psycopg

    with psycopg.connect(db.info.dsn, autocommit=True) as writer:
        store = ServingStore(writer)
        c["conversation_id"] = str(store.create_conversation(c, "BG fixture task"))
        c["task_id"] = str(uuid4())
        message = store.append_user_message(
            c, dict(role="user", parts=[], client_request_id=str(uuid4()))
        )
        c["agent_run_id"] = str(
            store.start_run(
                c,
                dict(
                    trigger_message_id=message["id"],
                    client_request_id=str(uuid4()),
                    model_profile="synthetic",
                    prompt_profile="evidence",
                    budget_profile="standard",
                    prompt_manifest_version="1",
                    runtime_version="BG",
                ),
            )["id"]
        )
    body = dict(
        version=2,
        source_asof=now,
        system_asof=now,
        catalogue={},
        readings=[],
        captures=[],
        decisions=[],
        representations={},
        selected_results=[],
    )
    for family in ["catalogue", "statistics", "records", "documents", "decisions"]:
        candidate = db.execute(
            "SELECT agent_v.manifest_candidates(%s,%s,%s) AS body", (family, now, now)
        ).fetchone()["body"]
        for key, value in candidate.items():
            if isinstance(value, dict):
                for k, v in value.items():
                    body[key].setdefault(k, []).extend(
                        x for x in v if x not in body[key].get(k, [])
                    )
            else:
                body[key].extend(x for x in value if x not in body[key])
    sha = db.execute(
        "SELECT serve.register_manifest(%s,%s) AS sha", (Jsonb(c), Jsonb(body))
    ).fetchone()["sha"]
    return c, sha, body


from contextlib import contextmanager


@contextmanager
def parser_role_adapter():
    """TEST ONLY: evpub jobs.py verifies outside ctx.writer; see lane report."""
    from unittest.mock import patch
    from railway_engine.acquisition.stats import jobs as stats_jobs

    original = stats_jobs.require_grouped_inputs

    def verify(connection, storage, payload):
        with connection.transaction():
            role = connection.execute(
                "SELECT current_setting('role') AS role"
            ).fetchone()["role"]
            connection.execute("SET LOCAL ROLE acq_writer")
            try:
                return original(connection, storage, payload)
            finally:
                from psycopg import sql
                from psycopg.pq import TransactionStatus

                if connection.info.transaction_status != TransactionStatus.INERROR:
                    connection.execute(
                        sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role))
                    )

    with patch.object(stats_jobs, "require_grouped_inputs", verify):
        yield


def _crash_callback(chain, claim):
    import os
    from unittest.mock import patch
    from railway_engine.acquisition.gateway import handlers
    from railway_engine.jobs.worker import HandlerContext

    with (
        patch.object(handlers, "make_gateway", chain.gateway),
        patch.object(chain.jobs, "complete", lambda *a, **kw: os._exit(91)),
    ):
        handlers.fetch(HandlerContext(chain.jobs, claim), claim.run["payload"])


def crash_and_recover(chain, db, inputs):
    import multiprocessing

    chain.start("process-crash")
    chain.fetch("rail_pa_total:data", inputs["data"])
    chain.fetch("eurostat:toc", inputs["toc"])
    claim = chain.claim("rail_pa_total:structure")
    chain.responses["rail_pa_total:structure"] = (200, inputs["structure"])
    process = multiprocessing.get_context("fork").Process(
        target=_crash_callback, args=(chain, claim)
    )
    process.start()
    process.join(20)
    if process.is_alive():
        process.terminate()
        process.join(5)
        raise AssertionError("Crash proof timed out")
    assert process.exitcode == 91
    assert (
        chain.group()["structure_fetch_id"] is None
        and chain.group()["sealed_at"] is None
    )
    db.execute(
        "UPDATE ops.run SET lease_expires_at=clock_timestamp()-interval '1 second' WHERE id=%s",
        (claim.run["id"],),
    )
    assert chain.jobs.reap() == 1
    chain.fetch("rail_pa_total:structure", inputs["structure"])
    chain.settle()
    assert chain.group()["sealed_at"]
    return {"exit_code": process.exitcode, "recovered": True}
