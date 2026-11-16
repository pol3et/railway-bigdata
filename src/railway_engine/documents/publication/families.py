"""Atomic family publication with a single bounded disjoint-update recompose."""

from copy import deepcopy
from psycopg.rows import tuple_row
from railway_engine.storage.manifests import ManifestStore, validate_manifest

FAMILIES = ("passages", "tables", "chunks_embeddings", "claims")


def compose_pages(connection, previous, replacement, pages):
    """Compose exact immutable members, refusing to cut a multipage table."""
    if (
        previous["document_id"] != replacement["document_id"]
        or previous["family"] != replacement["family"]
    ):
        raise ValueError("Incompatible generation composition")
    family = previous["family"]
    if family not in ("passages", "tables"):
        raise ValueError("Page composition requires passages or tables")
    chosen = set(pages)
    if (
        not chosen
        or sorted(chosen) != pages
        or {p["page_no"] for p in replacement["pages"]} != chosen
    ):
        raise ValueError("Replacement pages must exactly match requested pages")

    def selected(member):
        with connection.cursor(row_factory=tuple_row) as cur:
            if family == "passages":
                row = cur.execute(
                    "SELECT page_no FROM doc.passage WHERE id=%s", (member["id"],)
                ).fetchone()
                if row is None:
                    raise ValueError("Missing page member")
                return row[0] in chosen
            row = cur.execute(
                "SELECT pages FROM doc.doc_table WHERE id=%s", (member["id"],)
            ).fetchone()
            if row is None:
                raise ValueError("Missing table member")
            overlap = set(row[0]) & chosen
            if overlap and overlap != set(row[0]):
                raise ValueError("Cannot split multipage table")
            return bool(overlap)

    kept = [m for m in previous["members"] if not selected(m)]
    if any(not selected(m) for m in replacement["members"]):
        raise ValueError("Replacement member outside pages")
    result = deepcopy(replacement)
    result["pages"] = sorted(
        [p for p in previous["pages"] if p["page_no"] not in chosen]
        + replacement["pages"],
        key=lambda p: p["page_no"],
    )
    result["members"] = sorted(kept + replacement["members"], key=lambda m: m["id"])
    return result


class FamilyPublisher:
    def __init__(self, connection, storage):
        self.connection, self.storage = connection, storage
        self.manifests = ManifestStore(connection, storage)

    def _one(self, query, params=()):
        with self.connection.cursor(row_factory=tuple_row) as cur:
            row = cur.execute(query, params).fetchone()
            return row[0] if row else None

    def load(self, sha):
        if sha is None:
            return {"families": dict.fromkeys(FAMILIES)}
        value = self._one("SELECT body FROM raw.manifest WHERE sha256=%s", (sha,))
        if value is None:
            raise ValueError("Missing manifest")
        return value

    def publish(self, document_id, updates, *, expected_manifest_sha):
        if not updates or set(updates) - set(FAMILIES):
            raise ValueError("Invalid family update")
        with self.connection.transaction():
            self.connection.execute("SELECT raw.manifest_write_lock()")
            source = self._one("SELECT doc.lock_publication(%s)", (document_id,))
            current = self._one(
                "SELECT generation_manifest_sha FROM doc.document WHERE id=%s",
                (document_id,),
            )
            before = self.load(expected_manifest_sha)["families"]
            latest = self.load(current)["families"]
            replacements = {}
            for family, generation in updates.items():
                if (
                    generation["document_id"] != str(document_id)
                    or generation["family"] != family
                ):
                    raise ValueError("Generation identity mismatch")
                validate_manifest("document_generation", generation)
                replacements[family] = self.manifests.put(
                    "document_generation", generation, source_id=source, run_id=None
                )
            if current != expected_manifest_sha:
                # Exact duplicate retry is harmless, even with the original parent.
                if all(latest[k] == v for k, v in replacements.items()):
                    return current
                touched = set(updates)
                for generation in updates.values():
                    touched.update(
                        k for k, v in generation["depends_on"].items() if v is not None
                    )
                if any(before[k] != latest[k] for k in touched):
                    raise ValueError("GENERATION_CONFLICT")
            selected = dict(latest, **replacements)
            for family in ("chunks_embeddings", "claims"):
                if selected[family] is None:
                    continue
                generation = updates.get(family) or self.load(selected[family])
                if any(
                    generation["depends_on"][k] != selected[k]
                    for k in ("passages", "tables")
                ):
                    if family in updates:
                        raise ValueError(
                            "GENERATION_CONFLICT: incompatible dependencies"
                        )
                    selected[family] = None
            body = dict(version=1, document_id=str(document_id), families=selected)
            sha = self.manifests.put(
                "document_manifest", body, source_id=source, run_id=None
            )
            return self._one(
                "SELECT doc.advance_manifest(%s,%s,%s)", (document_id, current, sha)
            )


def publish_rows(connection, storage, document_id, reading_id, input_sha, rows, update):
    """Bridge immutable publisher rows to selected family generations."""
    from railway_engine.documents.parse.contracts import validate

    validate("publication", update, "FamilyUpdate")
    publisher = FamilyPublisher(connection, storage)
    prior = publisher.load(update["expected_manifest_sha"])["families"]
    updates = {}
    for family in update["families"]:
        key, kind = {
            "passages": ("passages", "passage"),
            "tables": ("tables", "table"),
            "claims": ("records", "claim"),
        }[family]
        members = [
            dict(kind=kind, id=row["id"])
            for row in rows.get(key, [])
            if family != "claims" or row["kind"] == "claim"
        ]
        gen = dict(
            version=1,
            document_id=str(document_id),
            family=family,
            input_manifest_sha=input_sha,
            pages=[
                dict(page_no=p["page_no"], reading_id=str(reading_id))
                for p in rows.get("pages", [])
            ],
            members=members,
            embedding_keys=[],
            depends_on=dict(passages=None, tables=None),
        )
        if family == "claims":
            gen["depends_on"] = {k: prior[k] for k in ("passages", "tables")}
        if update["pages"] is not None:
            selected_pages = set(update["pages"])
            gen["pages"] = [p for p in gen["pages"] if p["page_no"] in selected_pages]
            if family == "passages":
                keep = {
                    row["id"]
                    for row in rows.get("passages", [])
                    if row.get("page_no") in selected_pages
                }
            elif family == "tables":
                keep = set()
                for row in rows.get("tables", []):
                    overlap = set(row["pages"]) & selected_pages
                    if overlap and overlap != set(row["pages"]):
                        raise ValueError("Cannot split multipage table")
                    if overlap:
                        keep.add(row["id"])
            else:
                raise ValueError("Claims cannot use page subset updates")
            gen["members"] = [m for m in gen["members"] if m["id"] in keep]
        if update["pages"] is not None and prior[family]:
            gen = compose_pages(
                connection, publisher.load(prior[family]), gen, update["pages"]
            )
        updates[family] = gen
    return publisher.publish(
        document_id, updates, expected_manifest_sha=update["expected_manifest_sha"]
    )


def reading_generations(connection, reading_id):
    """Legacy jobs resolve only one complete, currently selected source reading."""
    with connection.cursor(row_factory=tuple_row) as cur:
        rows = cur.execute(
            """SELECT d.id,d.generation_manifest_sha,m.body FROM doc.document d
            JOIN core.reading r ON r.edition_id=d.edition_id
            JOIN raw.manifest m ON m.sha256=d.generation_manifest_sha WHERE r.id=%s""",
            (reading_id,),
        ).fetchall()
        if len(rows) != 1:
            raise ValueError("Legacy reading has no unambiguous document generation")
        document, head, manifest = rows[0]
        selected = manifest["families"]
        sha = selected["passages"]
        if not sha:
            raise ValueError("Legacy reading has no passage generation")
        gen = cur.execute(
            "SELECT body FROM raw.manifest WHERE sha256=%s", (sha,)
        ).fetchone()[0]
        pids = [m["id"] for m in gen["members"]]
        readings = {
            str(r[0])
            for r in cur.execute(
                "SELECT DISTINCT reading_id FROM doc.passage WHERE id=ANY(%s::uuid[])",
                (pids,),
            )
        }
        readings.update(p["reading_id"] for p in gen["pages"])
        if selected["tables"]:
            tables = cur.execute(
                "SELECT body FROM raw.manifest WHERE sha256=%s", (selected["tables"],)
            ).fetchone()[0]
            tids = [m["id"] for m in tables["members"]]
            readings.update(
                str(r[0])
                for r in cur.execute(
                    "SELECT DISTINCT reading_id FROM doc.doc_table WHERE id=ANY(%s::uuid[])",
                    (tids,),
                )
            )
        if readings != {str(reading_id)}:
            raise ValueError("Legacy reading generation is ambiguous or obsolete")
        return str(document), selected["passages"], selected["tables"]
