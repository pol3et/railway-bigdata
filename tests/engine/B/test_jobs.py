"""Real J/R/T providers; only public network responses are synthetic fixtures."""

import io
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row
from .test_projects import csv_bytes
from .test_publication import captured

from railway_engine.acquisition.gateway import FetchGateway
from railway_engine.acquisition.gateway.http import Response
from railway_engine.acquisition.projects import capture, handlers, publication
from railway_engine.acquisition.projects.portfolio import digest
from railway_engine.jobs import JobContext, Jobs
from railway_engine.jobs.worker import HandlerContext
from railway_engine.storage import Storage

FEED = b"<rss><channel><item><title>Koralmbahn</title><link>https://example.org/article</link><pubDate>Fri, 13 Nov 2026 12:00:00 GMT</pubDate></item></channel></rss>"


class PublicHTTP:
    @contextmanager
    def request(self, url, addresses, method, headers, body, timeout):
        if url.endswith("/robots.txt"):
            data = b"User-agent: *\nAllow: /"
            media = "text/plain"
        elif url.endswith("/image.png"):
            data = b"image-fixture"
            media = "image/png"
        elif url.endswith("/article"):
            data = b'<html><p>Railway</p><img src="/image.png"></html>'
            media = "text/html"
        else:
            data = FEED
            media = "application/rss+xml"
        yield Response(200, {"content-type": media}, io.BytesIO(data))


def setup_job(db, monkeypatch, key):
    source, sha, _fetch, root = captured(
        db, csv_bytes("beneficiaries"), "beneficiaries"
    )

    def make(ctx):
        connection = psycopg.connect(db.info.dsn, autocommit=True, row_factory=dict_row)
        return FetchGateway(
            Storage(root, connection),
            transport=PublicHTTP(),
            resolver=lambda host, port: ["93.184.216.34"],
        )

    monkeypatch.setattr(handlers, "make_gateway", make)
    # This fixture imports the shared capture helper but historically migrated only
    # pre-publication owners. Use the deployed manifest before the real handler.
    from infra.containers.platform_ops import migrate, ROOT
    import json

    applied = {
        r["file"] for r in db.execute("SELECT file FROM rail_migrations.applied")
    }
    entries = json.loads((ROOT / "contracts/migrations.json").read_text())["migrations"]
    owners = {v["owner"] for v in entries if v["file"] in applied} | {"TC", "EI", "EP"}
    migrate(ROOT, db.info.dsn, owners=owners)
    jobs = Jobs(db.info.dsn)
    workspace = db.execute(
        "SELECT id FROM app.workspace WHERE slug='system'"
    ).fetchone()["id"]
    context = JobContext(workspace_id=workspace, request_id=str(uuid4()))
    if key == "feed_poll":
        source = publication.register_source(
            db, "orf-steiermark", "Synthetic ORF feed", "news"
        )
        payload = {
            "source_id": source,
            "feed_url": "https://rss.orf.at/steiermark.xml",
            "keywords": ["bahn"],
            "window": {"from": "2026-11-13T00:00:00Z", "to": "2026-11-14T00:00:00Z"},
        }
    else:
        if key == "notice_parse":
            data = Path("tests/fixtures/B/notice.xml").read_bytes()
            art = Storage(root, db).put(
                io.BytesIO(data),
                {
                    "source_id": source,
                    "artifact_class": "notice",
                    "durability": "original",
                    "retention_class": "original",
                    "run_id": None,
                    "media_type": "application/xml",
                },
            )
            sha = art["sha256"]
            db.execute(
                "INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha) VALUES (%s,'notice','https://example.org/notice','{}','manual','http','new_bytes',%s)",
                (source, sha),
            )
        payload = {
            "source_id": source,
            "artifact_sha": sha,
            "parser_id": "eforms"
            if key == "notice_parse"
            else "cinea_csv:beneficiaries",
            "parser_version": "1",
            "config_digest": digest(key),
            "captured_at": db.execute(
                "SELECT captured_at FROM raw.fetch WHERE source_id=%s AND artifact_sha=%s ORDER BY captured_at DESC LIMIT 1",
                (source, sha),
            )
            .fetchone()["captured_at"]
            .isoformat()
            .replace("+00:00", "Z"),
        }
    submission = jobs.submit(
        "acq." + key + "@1", payload, "admin", context=context, trigger="manual"
    )
    claim = jobs.claim("B-test", lanes=["net", "cpu"], queue_keys=["acq." + key])
    return jobs, context, payload, submission, HandlerContext(jobs, claim), root


@pytest.mark.parametrize("key", ["projects_parse", "notice_parse", "feed_poll"])
def test_handler_duplicate_effect(db, monkeypatch, key):
    jobs, context, payload, submission, ctx, _root = setup_job(db, monkeypatch, key)
    fn = getattr(
        handlers,
        {
            "projects_parse": "parse_projects",
            "notice_parse": "parse_notice",
            "feed_poll": "poll_feed",
        }[key],
    )
    result = fn(ctx, payload)
    again = jobs.submit(
        "acq." + key + "@1", payload, "admin", context=context, trigger="manual"
    )
    assert again["run_id"] == submission["run_id"]
    assert (
        db.execute(
            "SELECT status FROM ops.run WHERE id=%s", (submission["run_id"],)
        ).fetchone()["status"]
        == "succeeded"
    )
    assert result["record_count"] > 0


@pytest.mark.parametrize("key", ["projects_parse", "notice_parse", "feed_poll"])
def test_handler_killed_at_publication(db, monkeypatch, key):
    jobs, _context, payload, submission, ctx, _root = setup_job(db, monkeypatch, key)
    fn = getattr(
        handlers,
        {
            "projects_parse": "parse_projects",
            "notice_parse": "parse_notice",
            "feed_poll": "poll_feed",
        }[key],
    )
    original = jobs.complete

    def die(*a, **kw):
        raise RuntimeError("Killed before publication commit")

    monkeypatch.setattr(jobs, "complete", die)
    with pytest.raises(RuntimeError):
        fn(ctx, payload)
    assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 0
    assert db.execute("SELECT count(*) AS n FROM acq.link_ref").fetchone()["n"] == 0
    monkeypatch.setattr(jobs, "complete", original)
    fn(ctx, payload)
    assert (
        db.execute(
            "SELECT status FROM ops.run WHERE id=%s", (submission["run_id"],)
        ).fetchone()["status"]
        == "succeeded"
    )


def test_real_warc_handoff_includes_context(db):
    _, _, _, root = captured(db, csv_bytes("beneficiaries"), "beneficiaries")
    gateway = FetchGateway(
        Storage(root, db),
        transport=PublicHTTP(),
        resolver=lambda host, port: ["93.184.216.34"],
    )
    source = publication.register_source(db, "test-news", "Synthetic publisher", "news")
    item = {
        "id": "test-news",
        "url": "https://example.org/article",
        "kind": "press",
        "publisher": "Synthetic publisher",
        "language": "de",
        "expected_media": "text/html",
        "retention": "original_bytes",
        "display": "excerpt",
        "acceptance": ["warc"],
    }
    result = capture.fetch_documents(gateway, [item], source_for=lambda item: source)[0]
    assert result["status"] == "stored", result
    assert result["checks"] == {"html_responses": 1, "image_responses": 1}
    assert result["handoff"]["context"]["workspace_id"]
    assert result["handoff"]["display"] == "excerpt"


def test_feed_xml_media_publishes_candidates(db, monkeypatch):
    # Same RSS bytes with generic XML media distinguish the B parser from R's
    # missing application/rss+xml allowlist entry (kept as a failing test above).
    original = PublicHTTP.request

    @contextmanager
    def xml_media(self, *args, **kwargs):
        with original(self, *args, **kwargs) as response:
            if response.headers["content-type"] == "application/rss+xml":
                response.headers["content-type"] = "application/xml"
            yield response

    monkeypatch.setattr(PublicHTTP, "request", xml_media)
    _jobs, _context, payload, _submission, ctx, _root = setup_job(
        db, monkeypatch, "feed_poll"
    )
    first = handlers.poll_feed(ctx, payload)
    assert first["record_count"] == 1
    assert db.execute("SELECT count(*) AS n FROM acq.link_ref").fetchone()["n"] == 1
