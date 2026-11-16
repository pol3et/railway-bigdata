"""Versioned local JSON encoding and registered, verified derivation manifests.

This is sorted-key UTF-8 JSON, not RFC 8785. The caller owns the transaction.
"""

import hashlib
import io
import json
from decimal import Decimal
from pathlib import PurePosixPath
from psycopg.rows import tuple_row

from railway_engine.documents.parse.contracts import validate

MAX_BYTES = 8 * 1024 * 1024
MAX_ENTRIES = 100_000
KINDS = {
    "input_manifest": "InputManifest",
    "document_generation": "Generation",
    "document_manifest": "DocumentManifest",
}


def canonical_bytes(value):
    def decimal(item):
        if isinstance(item, Decimal) and item.is_finite():
            return str(item)
        raise ValueError("Unsupported manifest value")

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=decimal,
    ).encode("utf-8")


def decode_manifest(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError("Manifest byte bound exceeded")

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate manifest key")
            result[key] = value
        return result

    def nonfinite(_):
        raise ValueError("Nonfinite manifest number")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=nonfinite)


def _entries(value):
    if isinstance(value, list):
        return len(value) + sum(_entries(v) for v in value)
    if isinstance(value, dict):
        return sum(_entries(v) for v in value.values())
    return 0


def validate_manifest(kind, body):
    if kind not in KINDS:
        raise ValueError("Unknown manifest kind")
    raw = canonical_bytes(body)
    if len(raw) > MAX_BYTES or _entries(body) > MAX_ENTRIES:
        raise ValueError("Manifest bound exceeded")
    validate("publication", body, KINDS[kind])
    if kind == "input_manifest":
        if not body["inputs"]:
            raise ValueError("Input manifest must retain inputs")
        identities = set()
        versions = {}
        for item in body["inputs"]:
            key = (item["sha256"], item["role"], item["member_path"])
            if key in identities:
                raise ValueError("Duplicate input")
            identities.add(key)
            version_key = (item["sha256"], item["member_path"])
            if version_key in versions and versions[version_key] != item["version"]:
                raise ValueError("Conflicting input versions")
            versions[version_key] = item["version"]
            path = item["member_path"]
            if path is not None and (
                str(PurePosixPath(path)) != path
                or PurePosixPath(path).is_absolute()
                or ".." in PurePosixPath(path).parts
                or "\\" in path
            ):
                raise ValueError("Unsafe member path")
        pages = body["recipe"]["pages"]
        if pages != sorted(set(pages)):
            raise ValueError("Pages must be sorted unique")
    elif kind == "document_generation":
        pages = body["pages"]
        if [p["page_no"] for p in pages] != sorted({p["page_no"] for p in pages}):
            raise ValueError("Duplicate or unordered pages")
        allowed = {
            "passages": "passage",
            "tables": "table",
            "chunks_embeddings": "chunk",
            "claims": "claim",
        }
        if any(m["kind"] != allowed[body["family"]] for m in body["members"]):
            raise ValueError("Wrong family member")
        if len({m["id"] for m in body["members"]}) != len(body["members"]):
            raise ValueError("Duplicate member")
    return body


def dependencies(kind, body):
    if kind == "input_manifest":
        return {i["sha256"] for i in body["inputs"]} | set(body["parent_manifests"])
    if kind == "document_generation":
        return {body["input_manifest_sha"]} | {
            s for s in body["depends_on"].values() if s
        }
    return {s for s in body["families"].values() if s}


class ManifestStore:
    def __init__(self, connection, storage):
        if storage.db is not connection:
            raise ValueError(
                "Manifest and storage must share the publication connection"
            )
        self.connection, self.storage = connection, storage

    def verify(self, sha):
        """Verify the entire registered closure under cleanup's graph fence."""
        self.connection.execute("SELECT raw.manifest_write_lock()")
        pending = [sha]
        seen = set()
        while pending:
            value = pending.pop()
            if value in seen:
                continue
            seen.add(value)
            if len(seen) > MAX_ENTRIES:
                raise ValueError("Manifest closure bound exceeded")
            self.storage.verify_integrity(value)
            with self.connection.cursor(row_factory=tuple_row) as cur:
                row = cur.execute(
                    "SELECT kind,body FROM raw.manifest WHERE sha256=%s", (value,)
                ).fetchone()
            if row:
                pending.extend(dependencies(row[0], row[1]))
        return seen

    def put(self, kind, body, *, source_id, run_id):
        validate_manifest(kind, body)
        self.connection.execute("SELECT raw.manifest_write_lock()")
        for sha in sorted(dependencies(kind, body)):
            self.verify(sha)
        raw = canonical_bytes(body)
        artifact = self.storage.put(
            io.BytesIO(raw),
            dict(
                source_id=str(source_id),
                run_id=run_id,
                artifact_class=kind,
                durability="unique_derived",
                retention_class="unique_derived",
                media_type="application/json",
                source_artifact_sha=None,
            ),
        )
        with self.connection.cursor(row_factory=tuple_row) as cur:
            sha = cur.execute(
                "SELECT raw.register_manifest(%s,%s)", (kind, raw)
            ).fetchone()[0]
        if sha != artifact["sha256"] or sha != hashlib.sha256(raw).hexdigest():
            raise ValueError("Manifest identity mismatch")
        return sha
