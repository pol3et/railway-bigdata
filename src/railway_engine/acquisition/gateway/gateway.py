import io
import json
import os
import re
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from warcio.statusandheaders import StatusAndHeaders
from warcio.warcwriter import WARCWriter

from .budget import HostBudget
from .http import FetchError, SafeTransport, resolve, validate_url

SAFE_HEADERS = {
    "content-type",
    "content-length",
    "content-encoding",
    "etag",
    "last-modified",
    "date",
    "location",
    "retry-after",
    "cache-control",
}
MEDIA = {
    "application/pdf",
    "application/json",
    "application/xml",
    "text/xml",
    "text/csv",
    "text/tab-separated-values",
    "text/plain",
    "text/html",
    "application/xhtml+xml",
    "application/zip",
    "application/gzip",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "image/svg+xml",
}


def accepted_media(source_key, url):
    """Publisher exceptions bind to a registered source and final resource URL.

    No wildcard MIME types; robots and embedded resources retain MEDIA. Check
    every redirect target rather than carrying an exception to another host.
    """
    target = urlsplit(url)
    extra = set()
    from railway_engine.documents.native.policy import enabled, media_types
    if enabled():
        extra.update(media_types())
    if target.scheme == "https" and target.port in (None, 443):
        if source_key == "eurostat-statistics" and target.hostname == "ec.europa.eu":
            from railway_engine.acquisition.stats.service import source_specs
            datasets = next(spec["datasets"] for spec in source_specs() if spec["source_key"] == source_key)
            registered = "(?:" + "|".join(re.escape(code) for code in datasets) + ")"
            if re.fullmatch(r"/eurostat/api/dissemination/sdmx/2\.1/data/" + registered + r"/?", target.path):
                extra.add("application/vnd.sdmx.data+csv")
            if re.fullmatch(r"/eurostat/api/dissemination/sdmx/2\.1/dataflow/ESTAT/" + registered + r"/1\.0/?", target.path):
                extra.add("application/vnd.sdmx.structure+xml")
        elif (source_key == "ksh-statistics" and target.hostname == "www.ksh.hu"
              and target.path == "/stadat_files/sza/en/sza0016.csv"):
            extra.add("application/octet-stream")
        elif (target.hostname == "rss.orf.at" and not target.query
              and (source_key, target.path) in {
                  ("orf-steiermark", "/steiermark.xml"),
                  ("orf-kaernten", "/kaernten.xml"),
              }):
            extra.update({"application/rss+xml", "application/atom+xml"})
    return MEDIA | extra


@dataclass
class Capture:
    url: str
    status: int
    headers: dict
    request_headers: dict
    method: str
    request_body: bytes | None
    body: object
    size: int
    captured_at: str


class Images(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag.lower() == "img" and attrs.get("src") and attrs["src"] not in self.urls:
            if attrs["src"].startswith("data:"):
                return  # inline images are already preserved in the HTML
            if len(self.urls) >= 32:
                raise FetchError("TOO_MANY_IMAGES")
            self.urls.append(attrs["src"])


class FetchGateway:
    def __init__(
        self,
        store,
        *,
        transport=None,
        resolver=resolve,
        budget=None,
        user_agent="RailwayCourse/1.0 (+https://github.com/pol3et/railway-bigdata)",
        byte_cap=25_000_000,
        timeout=60,
        media_policy=None,
    ):
        self.store, self.db = store, store.db
        self.transport, self.resolver = transport or SafeTransport(), resolver
        self.budget = budget or HostBudget(os.environ.get("RAIL_JOB_DATABASE_URL", self.db.info.dsn))
        self.user_agent, self.byte_cap, self.timeout = user_agent, byte_cap, timeout
        self.media_policy = media_policy

    def _prior(self, source_id, url, ref=None):
        with self.db.cursor(row_factory=dict_row) as c:
            return c.execute(
                "SELECT * FROM raw.fetch WHERE source_id=%s AND requested_uri=%s AND outcome<>'failed' AND (%s::jsonb IS NULL OR request=%s::jsonb) ORDER BY captured_at DESC,id DESC LIMIT 1",
                (
                    source_id,
                    url,
                    Jsonb(
                        {
                            "method": ref.get("method", "GET"),
                            "params": ref.get("params", {}),
                        }
                    )
                    if ref
                    else None,
                    Jsonb(
                        {
                            "method": ref.get("method", "GET"),
                            "params": ref.get("params", {}),
                        }
                    )
                    if ref
                    else None,
                ),
            ).fetchone()

    def _actor(self):
        return {
            "workspace_id": str(
                self.store.scalar("SELECT id FROM app.workspace WHERE slug='system'")
            ),
            "user_id": None,
        }

    @staticmethod
    def _retry(value):
        try:
            return max(0, float(value))
        except (ValueError, TypeError):
            try:
                return max(
                    0,
                    (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds(),
                )
            except (ValueError, TypeError, OverflowError):
                return 60

    @contextmanager
    def _admitted(self, host, deadline):
        while True:
            lease = self.budget.acquire(host)
            try:
                lease.__enter__()
                break
            except FetchError as e:
                delay = max(0.01, e.retry_after_s or 1)
                if (
                    e.code not in ("HOST_BUSY", "HOST_PAUSED")
                    or time.monotonic() + delay >= deadline
                ):
                    raise
                time.sleep(delay)
        try:
            yield
        finally:
            lease.__exit__(None, None, None)

    def _download(
        self,
        stack,
        url,
        *,
        headers=None,
        method="GET",
        body=None,
        cap=None,
        robots_check=None,
        deadline=None,
        source_key=None,
        policy_source_key=None,
    ):
        cap = self.byte_cap if cap is None else min(cap, self.byte_cap)
        deadline = deadline or time.monotonic() + self.timeout
        for redirect in range(6):
            url, host, _, addresses = validate_url(url, self.resolver)
            if time.monotonic() >= deadline:
                raise FetchError("TIMEOUT")
            delay = robots_check(url) if robots_check else 0
            sent = {
                "User-Agent": self.user_agent,
                "Host": urlsplit(url).netloc,
                "Accept-Encoding": "identity",
                **(headers or {}),
            }
            with self._admitted(host, deadline):
                try:
                    with self.transport.request(
                        url,
                        addresses,
                        method,
                        sent,
                        body,
                        max(0.1, deadline - time.monotonic()),
                    ) as response:
                        hdr = {
                            k.lower(): v
                            for k, v in response.headers.items()
                            if k.lower() in SAFE_HEADERS
                        }
                        status = response.status
                        if status in (301, 302, 303, 307, 308):
                            if redirect == 5 or not hdr.get("location"):
                                raise FetchError("REDIRECT_LIMIT")
                            url = urljoin(url, hdr["location"])
                            # Validators apply only to the original resource.
                            headers = {}
                            if status == 303:
                                method, body = "GET", None
                            continue
                        if status in (429, 503):
                            delay = self._retry(hdr.get("retry-after"))
                            self.budget.pause(host, delay, "retry_after")
                            raise FetchError("RATE_LIMITED", retry_after_s=delay)
                        if status in (401, 403):
                            self.budget.pause(host, 3600, "circuit_open")
                            raise FetchError("HOST_BLOCKED")
                        if status >= 500:
                            raise FetchError("HTTP_SERVER_ERROR")
                        try:
                            declared = (
                                int(hdr["content-length"])
                                if "content-length" in hdr
                                else None
                            )
                        except ValueError as e:
                            raise FetchError("INVALID_LENGTH") from e
                        if declared is not None and (declared < 0 or declared > cap):
                            raise FetchError("TOO_LARGE")
                        if (
                            status == 200
                            and hdr.get("content-type", "")
                            .split(";")[0]
                            .lower()
                            .strip()
                            not in (accepted_media(source_key, url) |
                                    (self.media_policy(policy_source_key, url) if self.media_policy else set()))
                        ):
                            raise FetchError("UNSUPPORTED_TYPE")
                        if (
                            hdr.get("content-encoding", "identity").lower()
                            != "identity"
                        ):
                            raise FetchError("UNSUPPORTED_ENCODING")
                        f = stack.enter_context(self.store.temporary_file())
                        size = 0
                        if status != 304:
                            while chunk := response.body.read(
                                min(65536, cap - size + 1)
                            ):
                                size += len(chunk)
                                if size > cap:
                                    raise FetchError("TOO_LARGE")
                                if time.monotonic() > deadline:
                                    raise FetchError("TIMEOUT")
                                f.write(chunk)
                            if declared is not None and declared != size:
                                raise FetchError("TRUNCATED_BODY")
                        f.seek(0)
                        return Capture(
                            url,
                            status,
                            hdr,
                            sent,
                            method,
                            body,
                            f,
                            size,
                            datetime.now(UTC).isoformat(),
                        )
                except (OSError, TimeoutError, HTTPException) as e:
                    raise FetchError("NETWORK_ERROR") from e
                finally:
                    if delay:
                        self.budget.pause(host, delay, "crawl_delay")
        raise FetchError("REDIRECT_LIMIT")

    def _record(
        self,
        ref,
        options,
        *,
        sha=None,
        status=None,
        headers=None,
        outcome="failed",
        prior=None,
        code=None,
        captured_at=None,
        rights_id=None,
    ):
        same_prior = prior if prior and prior["artifact_sha"] == sha else None
        return self.store.scalar(
            """INSERT INTO raw.fetch(source_id,run_id,request_key,requested_uri,request,trigger,capture_kind,
            conditional_request,http_status,response_headers,outcome,artifact_sha,prior_fetch_id,failure_code,captured_at,rights_check_id)
            VALUES (%s,%s,%s,%s,%s,%s,'http',%s,%s,%s,%s,%s,%s,%s,coalesce(%s::timestamptz,clock_timestamp()),%s) RETURNING id""",
            (
                options["source_id"],
                options.get("run_id"),
                ref["item_key"],
                ref["url"],
                Jsonb(
                    {
                        "method": ref.get("method", "GET"),
                        "params": ref.get("params", {}),
                    }
                ),
                options.get("trigger", "scheduled"),
                bool(
                    prior
                    and any(
                        k in prior["response_headers"]
                        for k in ("etag", "last-modified")
                    )
                ),
                status,
                Jsonb(headers or {}),
                outcome,
                sha,
                same_prior["id"] if same_prior else None,
                code,
                captured_at,
                rights_id,
            ),
        )

    def _persist(
        self,
        ref,
        options,
        capture,
        stream=None,
        artifact_class=None,
        media=None,
        prior=None,
        rights_id=None,
    ):
        result = {}

        def register(sha, count, existed):
            unchanged = prior is not None and prior["artifact_sha"] == sha
            outcome = "unchanged" if unchanged else "new_bytes"
            fetch_id = self._record(
                ref,
                options,
                sha=sha,
                status=capture.status,
                headers=capture.headers,
                outcome=outcome,
                prior=prior,
                captured_at=capture.captured_at,
                rights_id=rights_id,
            )
            result.update(
                fetch_id=str(fetch_id),
                kind="unchanged_hash" if unchanged else "new_bytes",
                artifact_sha=sha,
                byte_count=count,
                http_status=capture.status,
                headers_subset=capture.headers,
            )

        self.store._put(
            stream or capture.body,
            {
                "source_id": options["source_id"],
                "artifact_class": artifact_class
                or options.get("artifact_class", "publisher_response"),
                "durability": "original",
                "retention_class": "original",
                "run_id": options.get("run_id"),
                "media_type": media
                or capture.headers.get(
                    "content-type", "application/octet-stream"
                ).split(";")[0],
            },
            register,
        )
        return result

    def _robots(self, url, source_id, run_id, stack, deadline):
        p = urlsplit(url)
        robots_url = urlunsplit((p.scheme, p.netloc, "/robots.txt", "", ""))
        prior = self._prior(source_id, robots_url)
        if prior and (datetime.now(UTC) - prior["captured_at"]).total_seconds() < 86400:
            with self.store.open(
                prior["artifact_sha"],
                {"purpose": "robots", "actor_context": self._actor()},
            ) as f:
                data = f.read(1_000_001) if prior["http_status"] == 200 else b""
        else:
            capture = self._download(
                stack, robots_url, cap=1_000_000, deadline=deadline
            )
            if capture.status not in (200, 404, 410):
                raise FetchError("ROBOTS_UNAVAILABLE")
            data = capture.body.read()
            capture.body.seek(0)
            self._persist(
                {
                    "item_key": "robots",
                    "url": robots_url,
                    "method": "GET",
                    "params": {},
                },
                {"source_id": source_id, "run_id": run_id, "trigger": "manual"},
                capture,
                artifact_class="robots_txt",
                media="text/plain",
                prior=prior,
            )
            if capture.status != 200:
                data = b""
        parser = RobotFileParser()
        parser.parse(data.decode("utf-8", errors="replace").splitlines())
        if not parser.can_fetch(self.user_agent, url):
            raise FetchError("ROBOTS_DENIED")
        return parser.crawl_delay(self.user_agent) or parser.crawl_delay("*") or 0

    def fetch(
        self,
        ref,
        *,
        source_id,
        run_id=None,
        trigger="scheduled",
        artifact_class="publisher_response",
        _publish=None,
    ):
        options = {
            "source_id": source_id,
            "run_id": run_id,
            "trigger": trigger,
            "artifact_class": artifact_class,
        }
        prior = None
        try:
            source_key = self.store.scalar(
                "SELECT (SELECT source_key FROM raw.source WHERE id=%s AND "
                "((kind='statistical' AND source_key IN ('eurostat-statistics','ksh-statistics')) "
                "OR (kind='news' AND source_key IN ('orf-steiermark','orf-kaernten'))))", (source_id,)
            )
            policy_source_key = self.store.scalar(
                "SELECT (SELECT source_key FROM raw.source WHERE id=%s AND kind='statistical')", (source_id,)
            ) if self.media_policy else None
            url, _, _, _ = validate_url(ref["url"], self.resolver)
            method = ref.get("method", "GET").upper()
            if method not in ("GET", "POST"):
                raise FetchError("INVALID_METHOD")
            body = None
            if ref.get("params"):
                if method == "GET":
                    p = urlsplit(url)
                    url = urlunsplit(
                        (
                            p.scheme,
                            p.netloc,
                            p.path,
                            "&".join(
                                filter(
                                    None,
                                    [p.query, urlencode(ref["params"], doseq=True)],
                                )
                            ),
                            "",
                        )
                    )
                else:
                    body = json.dumps(ref["params"], separators=(",", ":")).encode()
            ref = dict(ref, url=url)
            prior = self._prior(source_id, url, ref)
            headers = {}
            if body is not None:
                headers["Content-Type"] = "application/json"
            if prior:
                for name, target in [
                    ("etag", "If-None-Match"),
                    ("last-modified", "If-Modified-Since"),
                ]:
                    if prior["response_headers"].get(name):
                        headers[target] = prior["response_headers"][name]
            with ExitStack() as stack:
                deadline = time.monotonic() + self.timeout

                def robots_check(target):
                    return self._robots(target, source_id, run_id, stack, deadline)

                capture = self._download(
                    stack,
                    url,
                    headers=headers,
                    method=method,
                    body=body,
                    robots_check=robots_check,
                    deadline=deadline,
                    source_key=source_key,
                    policy_source_key=policy_source_key,
                )
                if capture.status == 304:
                    if prior is None:
                        raise FetchError("INVALID_304")
                    # Do not report removed/corrupt bytes as a usable 304.
                    with self.store.open(
                        prior["artifact_sha"],
                        {"purpose": "conditional", "actor_context": self._actor()},
                    ):
                        pass

                    def unchanged():
                        fetch_id = self._record(
                            ref,
                            options,
                            sha=prior["artifact_sha"],
                            status=304,
                            headers=capture.headers,
                            outcome="not_modified",
                            prior=prior,
                            captured_at=capture.captured_at,
                            rights_id=prior["rights_check_id"],
                        )
                        return {
                            "kind": "not_modified",
                            "fetch_id": str(fetch_id),
                            "artifact_sha": prior["artifact_sha"],
                            "byte_count": self.store.scalar(
                                "SELECT byte_count FROM raw.artifact WHERE sha256=%s",
                                (prior["artifact_sha"],),
                            ),
                            "http_status": 304,
                            "headers_subset": capture.headers,
                            "injection_suspect": False,
                        }

                    return self._publication(unchanged, _publish)
                if capture.status in (404, 410):

                    def gone():
                        self._record(
                            ref,
                            options,
                            status=capture.status,
                            headers=capture.headers,
                            code="GONE",
                        )
                        return {
                            "kind": "gone",
                            "fetch_id": None,
                            "http_status": capture.status,
                            "headers_subset": capture.headers,
                        }

                    return self._publication(gone, _publish)
                if capture.status != 200:
                    raise FetchError("UNEXPECTED_STATUS")
                media = (
                    capture.headers.get("content-type", "")
                    .split(";")[0]
                    .strip()
                    .lower()
                )
                suspect = False
                stream = capture.body
                if media in ("text/html", "application/xhtml+xml"):
                    # Bounded HTML scan collects only embedded image resources.
                    images = Images()
                    tail = ""
                    while chunk := capture.body.read(65536):
                        text = chunk.decode("utf-8", errors="replace")
                        images.feed(text)
                        suspect |= bool(
                            re.search(
                                r"ignore (?:all |previous )?instructions|<\|(?:system|assistant)|you are (?:an? )?(?:ai|assistant)|display\s*:\s*none",
                                tail + text,
                                re.IGNORECASE,
                            )
                        )
                        tail = text[-128:]
                    capture.body.seek(0)
                    stream = stack.enter_context(self.store.temporary_file())
                    writer = WARCWriter(stream, gzip=False, warc_version="1.1")
                    self._warc(writer, capture)
                    total = capture.size
                    if len(images.urls) > 32:
                        raise FetchError("TOO_MANY_IMAGES")
                    for image_url in images.urls:
                        resource = self._download(
                            stack,
                            urljoin(capture.url, image_url),
                            cap=self.byte_cap - total,
                            robots_check=robots_check,
                            deadline=deadline,
                        )
                        if resource.status != 200 or not resource.headers.get(
                            "content-type", ""
                        ).startswith("image/"):
                            raise FetchError("IMAGE_UNAVAILABLE")
                        total += resource.size
                        self._warc(writer, resource)
                    stream.seek(0)
                    artifact_class, media = "warc", "application/warc"

                def captured():
                    source_kind = self.store.scalar(
                        "SELECT kind FROM raw.source WHERE id=%s", (source_id,)
                    )
                    rights_id = self.store.scalar(
                        "INSERT INTO acq.rights_check(host,url,display) VALUES (%s,%s,%s) RETURNING id",
                        (
                            urlsplit(capture.url).hostname,
                            capture.url,
                            "excerpt" if source_kind == "news" else "full",
                        ),
                    )
                    result = self._persist(
                        ref,
                        options,
                        capture,
                        stream,
                        artifact_class,
                        media,
                        prior,
                        rights_id,
                    )
                    result["injection_suspect"] = suspect
                    return result

                result = self._publication(captured, _publish)
                result["injection_suspect"] = suspect
                return result
        except FetchError as e:
            self._record(ref, options, code=e.code, prior=prior)
            raise

    def _publication(self, write, publish):
        if publish is None:
            with self.db.transaction():
                return write()

        def on_connection(connection):
            old_db, old_store_db = self.db, self.store.db
            self.db = self.store.db = connection
            try:
                return write()
            finally:
                self.db, self.store.db = old_db, old_store_db

        return publish(on_connection)

    @staticmethod
    def _warc(writer, capture):
        p = urlsplit(capture.url)
        target = urlunsplit(("", "", p.path, p.query, ""))
        request = writer.create_warc_record(
            capture.url,
            "request",
            payload=io.BytesIO(capture.request_body or b""),
            http_headers=StatusAndHeaders(
                f"{capture.method} {target} HTTP/1.1",
                list(capture.request_headers.items()),
                is_http_request=True,
            ),
        )
        writer.write_record(request)
        response = writer.create_warc_record(
            capture.url,
            "response",
            payload=capture.body,
            http_headers=StatusAndHeaders(
                f"{capture.status} OK",
                list(capture.headers.items()),
                protocol="HTTP/1.1",
            ),
            warc_headers_dict={
                "WARC-Concurrent-To": request.rec_headers.get_header("WARC-Record-ID"),
                "WARC-Date": capture.captured_at,
            },
        )
        writer.write_record(response)
