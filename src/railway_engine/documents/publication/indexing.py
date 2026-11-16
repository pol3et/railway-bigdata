"""Build chunks within immutable source readings, then select one composed index."""

import hashlib
import json
from collections import defaultdict
from copy import deepcopy
from psycopg.rows import dict_row
from railway_engine.db.time import CanonicalWriter
from railway_engine.documents.parse.publication import stable_id
from railway_engine.documents.search.chunks import chunk_passages
from railway_engine.documents.search.embeddings import checked_vector
from railway_engine.storage.manifests import canonical_bytes
from .families import FamilyPublisher
from .lineage import input_manifest


class GenerationIndexer:
    def __init__(self, connection, storage, *, embedder):
        self.connection, self.storage, self.embedder = connection, storage, embedder
        self.publisher = FamilyPublisher(connection, storage)

    def _rows(self, query, params=()):
        with self.connection.cursor(row_factory=dict_row) as cur:
            return cur.execute(query, params).fetchall()

    def index_generation(self, document_id, passages_sha, tables_sha, config):
        return self.publish_generation(
            self.prepare_generation(document_id, passages_sha, tables_sha, config)
        )

    def prepare_generation(self, document_id, passages_sha, tables_sha, config):
        if config.get("keyword_engine") not in ("builtin", "bm25"):
            raise ValueError("Unsupported keyword engine")
        if (
            set(config) != {"embedding_model", "model_revision", "keyword_engine"}
            or config["embedding_model"] != self.embedder.model
            or config["model_revision"] != self.embedder.revision
        ):
            raise ValueError("Embedding configuration mismatch")
        passages = self.publisher.load(passages_sha)
        tables = self.publisher.load(tables_sha) if tables_sha else None
        if passages.get("family") != "passages" or passages["document_id"] != str(
            document_id
        ):
            raise ValueError("Invalid passage generation")
        if tables and (
            tables.get("family") != "tables"
            or tables["document_id"] != str(document_id)
        ):
            raise ValueError("Invalid table generation")
        deps = dict(passages=passages_sha, tables=tables_sha)
        # Providers run before the publication transaction; activation checks dependencies again.
        pids = [m["id"] for m in passages["members"]]
        selected = self._rows(
            "SELECT * FROM doc.passage WHERE id=ANY(%s::uuid[]) ORDER BY reading_id,ordinal",
            (pids,),
        )
        table_rows = {}
        if tables:
            for table in self._rows(
                "SELECT * FROM doc.doc_table WHERE id=ANY(%s::uuid[])",
                ([m["id"] for m in tables["members"]],),
            ):
                table["cells"] = self._rows(
                    "SELECT * FROM doc.table_cell WHERE table_id=%s ORDER BY r,c",
                    (table["id"],),
                )
                table_rows[str(table["passage_id"])] = table
        anchors = set(table_rows) - set(pids)
        if anchors:
            selected.extend(
                self._rows(
                    "SELECT * FROM doc.passage WHERE id=ANY(%s::uuid[]) ORDER BY reading_id,ordinal",
                    (sorted(anchors),),
                )
            )
            pids.extend(sorted(anchors))
        groups = defaultdict(list)
        for p in selected:
            groups[str(p["reading_id"])].append(p)
        recipe = hashlib.sha256(
            canonical_bytes(
                dict(
                    chunker="aligned/1",
                    keyword_engine=config["keyword_engine"],
                    depends_on=deps,
                    passages=pids,
                )
            )
        ).hexdigest()
        chunks = []
        for reading, rows in sorted(groups.items()):
            for chunk in chunk_passages(rows, tables=table_rows):
                chunk["ordinal"] = len(chunks)
                chunk["id"] = stable_id(
                    "generation-chunk/1",
                    recipe,
                    [x["passage_id"] for x in chunk["links"]],
                    chunk["ordinal"],
                )
                chunk["source_reading"] = reading
                chunks.append(chunk)
        embeddings = []
        failures = []
        for chunk in chunks:
            try:
                vectors = self.embedder.encode([chunk["search_text"]])
                if len(vectors) != 1:
                    raise ValueError("Embedding batch mismatch")
                vector = checked_vector(vectors[0])
            except Exception:
                failures.append(
                    dict(
                        id=chunk["id"],
                        code="EMBEDDING_UNAVAILABLE",
                        detail="Local dense encoding failed; keyword search remains available.",
                    )
                )
                continue
            embeddings.append(
                dict(
                    chunk_id=chunk["id"],
                    model=self.embedder.model,
                    model_revision=self.embedder.revision,
                    dimension=self.embedder.dimension,
                    input_digest=hashlib.sha256(
                        chunk["search_text"].encode()
                    ).hexdigest(),
                    vec=json.dumps(vector, allow_nan=False),
                    state="ready",
                )
            )
        return dict(
            document_id=str(document_id),
            passages=passages,
            tables=tables,
            deps=deps,
            config=config,
            chunks=chunks,
            embeddings=embeddings,
            failures=failures,
            groups=list(groups),
        )

    def publish_generation(self, prepared):
        (
            document_id,
            passages,
            tables,
            deps,
            config,
            chunks,
            embeddings,
            failures,
            groups,
        ) = (
            prepared[k]
            for k in (
                "document_id",
                "passages",
                "tables",
                "deps",
                "config",
                "chunks",
                "embeddings",
                "failures",
                "groups",
            )
        )
        with self.connection.transaction():
            source = self.publisher._one(
                "SELECT doc.lock_publication(%s)", (document_id,)
            )
            head = self.publisher._one(
                "SELECT generation_manifest_sha FROM doc.document WHERE id=%s",
                (document_id,),
            )
            current = self.publisher.load(head)["families"]
            if any(current[k] != v for k, v in deps.items()):
                raise ValueError("GENERATION_CONFLICT: obsolete indexing job")
            parent_inputs = [passages["input_manifest_sha"]] + (
                [tables["input_manifest_sha"]] if tables else []
            )
            entries = []
            for sha in parent_inputs:
                for entry in self.publisher.load(sha)["inputs"]:
                    if entry not in entries:
                        entries.append(entry)
            body = input_manifest(
                entries,
                processor_key="doc.embed@1",
                processor_version="1",
                code_path=__file__,
                settings=config,
                pages=[p["page_no"] for p in passages["pages"]],
                models=[
                    dict(name=self.embedder.model, revision=self.embedder.revision)
                ],
                parents=parent_inputs,
            )
            input_sha = self.publisher.manifests.put(
                "input_manifest", body, source_id=source, run_id=None
            )
            generation = dict(
                version=1,
                document_id=str(document_id),
                family="chunks_embeddings",
                input_manifest_sha=input_sha,
                pages=passages["pages"],
                members=[dict(kind="chunk", id=c["id"]) for c in chunks],
                embedding_keys=[],
                depends_on=deps,
            )
            # Chunk ownership is immutable even when an embedding retry adds keys.
            chunk_generation = self.publisher.manifests.put(
                "document_generation", generation, source_id=source, run_id=None
            )
            existing = {
                str(r["id"])
                for r in self._rows(
                    "SELECT id FROM doc.chunk WHERE id=ANY(%s::uuid[])",
                    ([c["id"] for c in chunks],),
                )
            }
            existing_embeddings = {
                (str(e["chunk_id"]), e["model"], e["model_revision"])
                for e in self._rows(
                    "SELECT chunk_id,model,model_revision FROM doc.chunk_embedding WHERE chunk_id=ANY(%s::uuid[])",
                    ([c["id"] for c in chunks],),
                )
            }
            for reading in groups:
                rows = dict(chunks=[], chunk_passages=[], chunk_embeddings=[])
                ids = {c["id"] for c in chunks if c["source_reading"] == reading}
                for chunk in chunks:
                    if chunk["source_reading"] != reading or chunk["id"] in existing:
                        continue
                    rows["chunks"].append(
                        {
                            k: v
                            for k, v in chunk.items()
                            if k not in ("links", "source_reading")
                        }
                        | dict(generation_sha=chunk_generation)
                    )
                    rows["chunk_passages"].extend(
                        dict(chunk_id=chunk["id"], **link) for link in chunk["links"]
                    )
                rows["chunk_embeddings"] = [
                    e
                    for e in embeddings
                    if e["chunk_id"] in ids
                    and (e["chunk_id"], e["model"], e["model_revision"])
                    not in existing_embeddings
                ]
                CanonicalWriter(self.connection).append_search(reading, rows)
            # Preserve successfully stored keys if a later provider attempt fails.
            ready = self._rows(
                "SELECT chunk_id,model,model_revision FROM doc.chunk_embedding WHERE chunk_id=ANY(%s::uuid[]) AND model=%s AND model_revision=%s AND state='ready'",
                (
                    [c["id"] for c in chunks],
                    self.embedder.model,
                    self.embedder.revision,
                ),
            )
            generation["embedding_keys"] = sorted(
                [
                    dict(
                        chunk_id=str(e["chunk_id"]),
                        model=e["model"],
                        model_revision=e["model_revision"],
                    )
                    for e in ready
                ],
                key=lambda e: e["chunk_id"],
            )
            ready_ids = {str(e["chunk_id"]) for e in ready}
            failures = [f for f in failures if f["id"] not in ready_ids]
            manifest = self.publisher.publish(
                document_id,
                {"chunks_embeddings": generation},
                expected_manifest_sha=head,
            )
            sha = self.publisher.load(manifest)["families"]["chunks_embeddings"]
        return dict(
            chunks=len(chunks),
            embeddings=len(ready),
            failures=failures,
            keyword_engine=config["keyword_engine"],
            generation_sha=sha,
        )
