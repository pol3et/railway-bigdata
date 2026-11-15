"""Capture orchestration delegates every HTTP/body write to R."""

import io
from datetime import UTC

from warcio.archiveiterator import ArchiveIterator

from .contracts import validate
from .seeds import inspect_pdf, item_ref


def _capture_details(gateway, source_id, sha, fetch_id):
    from psycopg.rows import dict_row

    with gateway.db.cursor(row_factory=dict_row) as c:
        row = c.execute(
            """SELECT f.id,f.captured_at,a.byte_count,a.media_type,r.rights_case,r.retention,r.display
           FROM raw.fetch f JOIN raw.artifact a ON a.sha256=f.artifact_sha
           LEFT JOIN acq.rights_check r ON r.id=f.rights_check_id
           WHERE f.id=%s AND f.source_id=%s AND f.artifact_sha=%s AND f.outcome<>'failed'""",
            (fetch_id, source_id, sha),
        ).fetchone()
        if row is None:
            raise ValueError("Missing capture registration")
        return row


def fetch_documents(gateway, documents, *, source_for, observer=None):
    results = []
    for item in documents:
        entry = {
            "id": item["id"],
            "url": item["url"],
            "kind": item["kind"],
            "status": "unavailable",
        }
        try:
            if item.get("selection_status") == "unresolved":
                entry["reason"] = "source_selection_unresolved"
                results.append(entry)
                if observer:
                    observer(entry)
                continue
            source = source_for(item)
            outcome = gateway.fetch(
                item_ref(item),
                source_id=source,
                trigger="manual",
                artifact_class="document_original",
            )
            entry["outcome"] = outcome
            sha = outcome.get("artifact_sha")
            if sha:
                details = _capture_details(gateway, source, sha, outcome.get("fetch_id"))
                from uuid import uuid4

                workspace = gateway.db.execute(
                    "SELECT id FROM app.workspace ORDER BY id LIMIT 1"
                ).fetchone()
                context = {
                    "workspace_id": str(workspace["id"]),
                    "user_id": None,
                    "conversation_id": None,
                    "agent_run_id": None,
                    "turn_id": None,
                    "root_run_id": None,
                    "request_id": str(uuid4()),
                }
                with gateway.store.open(
                    sha,
                    {
                        "purpose": "seed_acceptance",
                        "actor_context": {
                            "workspace_id": str(
                                gateway.store.scalar(
                                    "SELECT id FROM app.workspace WHERE slug='system'"
                                )
                            ),
                            "user_id": None,
                        },
                    },
                ) as f:
                    data = f.read()
                entry.update(
                    sha256=sha, byte_count=len(data), fetch_id=str(details["id"])
                )
                if item["expected_media"] == "application/pdf":
                    if not data.startswith(b"%PDF-"):
                        raise ValueError("Expected PDF")
                    checks = inspect_pdf(data)
                    entry["checks"] = checks
                    if item["kind"] == "scan" and not checks["scan_accepted"]:
                        raise ValueError("Scan predicate failed")
                    if item["kind"] != "scan" and not checks["text_pages"]:
                        raise ValueError("Text PDF predicate failed")
                else:
                    types = []
                    for record in ArchiveIterator(io.BytesIO(data)):
                        if record.rec_type == "response" and record.http_headers:
                            types.append(
                                record.http_headers.get_header("Content-Type") or ""
                            )
                    entry["checks"] = {
                        "html_responses": sum("text/html" in x for x in types),
                        "image_responses": sum(x.startswith("image/") for x in types),
                    }
                    if (
                        not entry["checks"]["html_responses"]
                        or not entry["checks"]["image_responses"]
                    ):
                        raise ValueError("WARC HTML/images predicate failed")
                handoff = {
                    "artifact_sha256": sha,
                    "media_type": details["media_type"],
                    "source_url": item["url"],
                    "captured_at": details["captured_at"]
                    .astimezone(UTC)
                    .isoformat()
                    .replace("+00:00", "Z"),
                    "retention": details["retention"],
                    "display": details["display"],
                    "rights_case": details["rights_case"],
                    "language_hint": item["language"],
                    "doc_type_hint": item["kind"],
                    "pages": None,
                    "priority_class": "admin",
                    "trigger": "batch",
                    "conversation_id": None,
                    "turn_id": None,
                    "context": context,
                }
                validate("schema/handoff.schema.json", handoff)
                entry.update(status="stored", handoff=handoff)
            else:
                entry["reason"] = outcome.get("error_code") or outcome["kind"]
        except Exception as exc:  # noqa: BLE001 - per-source boundary records sanitized failure metadata
            # Metadata only. Do not echo response bodies, connection strings or secrets.
            entry.update(
                status="unavailable", reason=getattr(exc, "code", type(exc).__name__)
            )
        results.append(entry)
        if observer:
            observer(entry)
    return results
