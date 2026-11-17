"""Fetch-button service. URLs are looked up from held IDs, never tool input."""

from datetime import UTC, datetime
from contextlib import nullcontext
from urllib.parse import urlsplit
from uuid import UUID
import psycopg
from psycopg.types.json import Jsonb

from railway_engine.acquisition.gateway.http import FetchError, resolve, validate_url


class FetchService:
    def __init__(self, jobs, *, runner_verified=False, resolver=resolve):
        self.jobs, self.runner_verified, self.resolver = jobs, runner_verified, resolver

    @staticmethod
    def _refused(code):
        return {
            "request_id": None,
            "root_run_id": None,
            "status": "refused",
            "refusal_code": code,
            "eta_s": None,
            "existing_document_id": None,
        }

    def request_fetch(
        self,
        link_id,
        purpose,
        *,
        context,
        page_hint=None,
        requested_by="user",
        reason=None,
        offer=None,
        connection=None,
    ):
        if not self.runner_verified:
            return self._refused("RUNNER_NOT_VERIFIED")
        if requested_by not in ("user", "admin"):
            return self._refused("AGENT_FETCH_DEFERRED")
        if purpose not in ("read_page", "store_document") or (
            page_hint is not None and (type(page_hint) is not int or page_hint < 1)
        ):
            return self._refused("INVALID_REQUEST")
        try:
            link_id = UUID(str(link_id))
        except (ValueError, TypeError):
            return self._refused("NOT_A_KNOWN_REFERENCE")
        with (nullcontext(connection) if connection is not None else self.jobs.connection()) as db, db.transaction():
            held = db.execute(
                "SELECT * FROM acq.link_ref WHERE link_id=%s", (link_id,)
            ).fetchone()
            if held is None or held["origin"] == "user_message":
                return self._refused("NOT_A_KNOWN_REFERENCE")
            if context.user_id is None:
                return self._refused("USER_REQUIRED")
            user = db.execute(
                "SELECT platform_role,status FROM app.user_account WHERE id=%s",
                (context.user_id,),
            ).fetchone()
            if (
                user is None
                or user["status"] != "active"
                or (requested_by == "admin" and user["platform_role"] != "admin")
            ):
                return self._refused("FORBIDDEN")

            if offer is not None:
                if (str(context.workspace_id) != offer['workspace_id']
                        or str(context.conversation_id) != offer['conversation_id']
                        or str(link_id) != offer['link_id'] or purpose != 'store_document'
                        or page_hint is not None or reason is not None):
                    raise psycopg.errors.InsufficientPrivilege('Offer unavailable')
                db.execute('SELECT conv.stream_fetch_scope(%s,%s)',
                    (Jsonb(dict(workspace_id=str(context.workspace_id), user_id=str(context.user_id))),context.conversation_id))
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                       ('fetch-quota:' + str(context.workspace_id),))
            existing = db.execute('SELECT * FROM acq.fetch_request WHERE request_id=%s', (context.request_id,)).fetchone()
            if existing:
                if (existing['workspace_id'] != context.workspace_id
                        or existing['conversation_id'] != context.conversation_id
                        or existing['link_id'] != link_id
                        or (offer is not None and str(existing.get('offer_id')) != offer['offer_id'])):
                    raise psycopg.errors.SerializationFailure('Request target differs')
                return self._receipt(existing, duplicate=True)
            if offer is not None:
                prior = db.execute('''SELECT * FROM acq.fetch_request WHERE workspace_id=%s
                    AND conversation_id=%s AND link_id=%s AND snapshot_sha256=%s''',
                    (context.workspace_id,context.conversation_id,link_id,offer['snapshot_sha256'])).fetchone()
                if prior:
                    return self._receipt(prior, duplicate=True)

            def refuse(code):
                db.execute(
                    """INSERT INTO acq.fetch_request(request_id,link_id,reason,workspace_id,conversation_id,requested_by_kind,requested_by_user_id,refusal_code,offer_id,snapshot_sha256)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        context.request_id,
                        link_id,
                        reason,
                        context.workspace_id,
                        context.conversation_id,
                        requested_by,
                        context.user_id,
                        code,
                        offer['offer_id'] if offer else None,
                        offer['snapshot_sha256'] if offer else None,
                    ),
                )
                return dict(self._refused(code), request_id=str(context.request_id))

            try:
                url, host, _, _ = validate_url(held["url"], self.resolver)
            except FetchError as e:
                return refuse(e.code)
            if host != held["host"].lower().rstrip("."):
                return refuse("INVALID_REFERENCE")
            prior = db.execute(
                """SELECT * FROM acq.fetch_request WHERE link_id=%s AND workspace_id=%s
                AND conversation_id IS NOT DISTINCT FROM %s AND snapshot_sha256 IS NULL
                AND root_run_id IS NOT NULL ORDER BY requested_at DESC LIMIT 1""",
                (link_id, context.workspace_id, context.conversation_id),
            ).fetchone()
            if prior and offer is None:
                state = self._status(db, prior, context)
                if state["status"] not in ("failed", "refused"):
                    return {
                        "request_id": str(prior["request_id"]),
                        "root_run_id": str(prior["root_run_id"]),
                        "status": "duplicate",
                        "refusal_code": None,
                        "eta_s": 0 if state["status"] == "ready" else 60,
                        "existing_document_id": state.get("document_id"),
                    }
            counts = db.execute(
                """SELECT count(*) FILTER (WHERE requested_at>=clock_timestamp()-interval '1 day') AS daily,
                count(*) FILTER (WHERE conversation_id IS NOT DISTINCT FROM %s AND requested_at>=clock_timestamp()-interval '1 hour') AS hourly
                FROM acq.fetch_request WHERE workspace_id=%s""",
                (context.conversation_id, context.workspace_id),
            ).fetchone()
            if counts["daily"] >= 100 or (
                context.conversation_id is not None and counts["hourly"] >= 10
            ):
                return refuse("QUOTA_EXCEEDED")
            locator = held["locator"] or {}
            source_id = locator.get("source_id")
            if held["found_in_artifact_sha"]:
                row = db.execute(
                    "SELECT source_id FROM raw.artifact WHERE sha256=%s",
                    (held["found_in_artifact_sha"],),
                ).fetchone()
                source_id = str(row["source_id"]) if row else source_id
            if source_id is None:
                # Newly held public-page hosts get a normal source identity. No
                # claim is made that their content has already been collected.
                source_key = "held-host:" + host
                db.execute(
                    "INSERT INTO raw.source(source_key,publisher_label,kind,home_url,reuse_class) VALUES (%s,%s,'news',%s,'keep_full_excerpt_link') ON CONFLICT DO NOTHING",
                    (source_key, host, urlsplit(url).scheme + "://" + host),
                )
                source_id = str(
                    db.execute(
                        "SELECT id FROM raw.source WHERE source_key=%s", (source_key,)
                    ).fetchone()["id"]
                )
            payload = {
                "source_id": str(source_id),
                "item": {
                    "item_key": "link:" + str(link_id),
                    "url": url,
                    "method": "GET",
                    "params": {},
                },
                "window": ('snapshot:' + offer['snapshot_sha256']) if offer else datetime.now(UTC).date().isoformat(),
                "artifact_class": "document_original",
            }
            if page_hint is not None:
                payload["pages"] = [page_hint]
            submitted = self.jobs.submit(
                "acq.fetch@2" if offer else "acq.fetch@1",
                payload,
                "interactive",
                context=context,
                connection=db,
                trigger="on_request",
                requested_by=requested_by,
            )
            db.execute(
                """INSERT INTO acq.fetch_request(request_id,link_id,reason,workspace_id,conversation_id,requested_by_kind,requested_by_user_id,root_run_id,offer_id,snapshot_sha256)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    context.request_id,
                    link_id,
                    reason,
                    context.workspace_id,
                    context.conversation_id,
                    requested_by,
                    context.user_id,
                    submitted["run_id"],
                    offer['offer_id'] if offer else None,
                    offer['snapshot_sha256'] if offer else None,
                ),
            )
            return {
                "request_id": str(context.request_id),
                "root_run_id": str(submitted["run_id"]),
                "status": "duplicate" if submitted["duplicate_of"] else "accepted",
                "refusal_code": None,
                "eta_s": 60,
                "existing_document_id": None,
            }

    @staticmethod
    def _receipt(request, *, duplicate):
        return dict(request_id=str(request['request_id']),
                    root_run_id=str(request['root_run_id']) if request['root_run_id'] else None,
                    status='duplicate' if duplicate else ('refused' if request['refusal_code'] else 'accepted'),
                    refusal_code=request['refusal_code'], eta_s=60, existing_document_id=None)

    def fetch_status(self, request_id, *, context):
        try:
            request_id = UUID(str(request_id))
        except (ValueError, TypeError):
            return {"status": "refused", "error_code": "NOT_FOUND"}
        with self.jobs.connection() as db:
            request = db.execute(
                "SELECT * FROM acq.fetch_request WHERE request_id=%s AND workspace_id=%s AND conversation_id IS NOT DISTINCT FROM %s",
                (request_id, context.workspace_id, context.conversation_id),
            ).fetchone()
            if request is None:
                return {"status": "refused", "error_code": "NOT_FOUND"}
            return self._status(db, request, context)

    def _status(self, db, request, context):
        result = {
            "status": "queued",
            "artifact_sha": None,
            "document_id": None,
            "retention": "original_bytes",
            "display": "excerpt",
            "rights_case": "R3",
            "error_code": None,
            "injection_suspect": False,
        }
        if request["refusal_code"]:
            return dict(result, status="refused", error_code=request["refusal_code"])
        runs = db.execute(
            "SELECT * FROM ops.run WHERE workspace_id=%s AND root_run_id=%s ORDER BY queued_at,id",
            (context.workspace_id, request["root_run_id"]),
        ).fetchall()
        captures = [r for r in runs if r["processor_key"] == "acq.fetch@1"]
        if not captures:
            return dict(result, status="failed", error_code="RUN_MISSING")
        run = captures[-1]
        captured = next(
            (r for r in reversed(captures) if r["status"] == "succeeded"), None
        )
        if captured:
            data = captured["result"] or {}
            if data.get("kind") == "gone":
                return dict(result, status="failed", error_code="GONE")
            sha = data.get("artifact_sha")
            result.update(
                status="stored",
                artifact_sha=sha,
                injection_suspect=bool(data.get("injection_suspect")),
            )
            parses = [r for r in runs if r["processor_key"] in (
                "doc.parse@1", "doc.parse_on_request@1",
            )]
            selected_reading = None
            if parses:
                latest = parses[-1]
                parsed = latest["result"] or {}
                if parsed.get("status") == "failed":
                    code = "NO_READABLE_TEXT" if "NO_READABLE_TEXT" in parsed.get("flags", []) else "PARSE_FAILED"
                    return dict(result, status="failed", error_code=code)
                if latest["status"] in ("failed", "cancelled") and latest["final"]:
                    return dict(result, status="failed", error_code=latest["error_code"] or "PARSE_FAILED")
                selected_reading = parsed.get("parse_run_id")
                if selected_reading is None:
                    return dict(result, status="parsing")
            docs = db.execute(
                """SELECT d.id,d.retention,d.display,d.rights_case,r.role,r.reading_status,
                    r.parse_status,r.instruction_like_text,r.has_text
                FROM doc.document d LEFT JOIN LATERAL (
                    SELECT c.id,c.role,c.status AS reading_status,c.published_at,
                        p.status AS parse_status,p.instruction_like_text,
                        doc.has_readable_passages(c.id,d.id) AS has_text
                    FROM core.reading c LEFT JOIN doc.parse_run p ON p.reading_id=c.id
                    WHERE c.edition_id=d.edition_id AND c.role='primary' AND c.status='published'
                        AND (%s::uuid IS NULL OR c.id=%s::uuid)
                    ORDER BY c.published_at DESC,c.id DESC LIMIT 1
                ) r ON true
                WHERE d.artifact_sha=%s ORDER BY r.published_at DESC NULLS LAST,r.id DESC""",
                (selected_reading, selected_reading, sha),
            ).fetchall()
            for d in docs:
                if d["reading_status"] == "published" and d["parse_status"] in ("text_ready", "published"):
                    if not d["has_text"]:
                        return dict(result, status="failed", error_code="NO_READABLE_TEXT")
                    return dict(
                        result, status="ready", document_id=str(d["id"]),
                        retention=d["retention"], display=d["display"], rights_case=d["rights_case"],
                        injection_suspect=result["injection_suspect"] or bool(d["instruction_like_text"]),
                    )
            if docs or parses:
                result["status"] = "parsing"
        elif run["status"] in ("failed", "cancelled") and run["final"]:
            result.update(status="failed", error_code=run["error_code"] or "CANCELLED")
        elif run["status"] == "running":
            result["status"] = "fetching"
        return result
