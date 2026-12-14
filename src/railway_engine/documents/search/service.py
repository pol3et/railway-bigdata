"""Postgres-backed search. The caller owns connections and transactions.

Metadata is read with an explicitly supplied read-only service connection, as in
E. Publication uses T's doc_writer capability; no table grants are installed here.
"""

import os
import hashlib
import json
import re
import unicodedata
from datetime import date
from uuid import UUID

from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from railway_engine.db.time import CanonicalWriter
from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.service import publication_role

from .chunks import CONFIGS, chunk_passages
from .embeddings import checked_vector
from .projection import SearchError, project_hit, project_passage
from .ranking import FusionGuard, reciprocal_rank_fusion


def unaccent(text):
    return "".join(
        c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)
    )


def literal_query(text):
    return " OR ".join('"' + term + '"' for term in re.findall(r"[\w-]+", text))


class SearchService:
    def __init__(
        self,
        connection,
        *,
        embedder,
        guard=None,
        evidence_connection=None,
        storage=None,
    ):
        self.connection, self.embedder = connection, embedder
        self.storage = storage
        self.evidence_connection = evidence_connection or connection
        self.guard = guard or FusionGuard()
        self.context = None
        self.manifest_sha = None

    @classmethod
    def for_task(cls, connection, context, manifest_sha, *, embedder):
        """Request readers use TC's capability-scoped manifest functions only.

        The ordinary constructor remains the offline indexing/evaluation adapter.
        There is deliberately no fallback to its live queries in this mode.
        """
        if (
            not isinstance(manifest_sha, str)
            or not re.fullmatch(r"[0-9a-f]{64}", manifest_sha)
            or not context.get("task_id")
        ):
            raise ValueError("A task evidence manifest is required")
        service = cls(connection, embedder=embedder)
        service.context, service.manifest_sha = dict(context), manifest_sha
        return service

    def _manifest_rows(self, family, ids):
        if len(ids) > 256:
            raise ValueError("At most 256 frozen identities may be read")
        return self.connection.execute(
            "SELECT agent_v.manifest_rows(%s,%s,%s,%s::uuid[])",
            (Jsonb(self.context), self.manifest_sha, family, ids),
        ).fetchone()[0]

    def _evidence_rows(self, query, params=()):
        with self.evidence_connection.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            return cur.fetchall()

    def _active_readings(self):
        if self.manifest_sha is not None:
            raise ValueError("Task reads must use the manifest functions")
        return [
            row["id"]
            for row in self._evidence_rows("SELECT id FROM agent_v.document_readings()")
        ]

    def _rows(self, query, params=()):
        with self.connection.cursor(row_factory=dict_row) as cur:
            cur.execute(query, params)
            return cur.fetchall()

    def keyword_engine(self):
        row = self._rows(
            "SELECT obj_description(oid,'pg_extension')::jsonb AS probe FROM pg_extension WHERE extname='vector'"
        )[0]
        engine = row["probe"]["keyword_engine"]
        if engine not in {"bm25", "builtin"}:
            raise ValueError("keyword engine not qualified")
        return engine

    def _tables(self, reading_id):
        tables = self._rows(
            "SELECT id,passage_id,title FROM doc.doc_table WHERE reading_id=%s ORDER BY table_key",
            (reading_id,),
        )
        return {
            str(t["passage_id"]): dict(
                t,
                cells=self._rows(
                    "SELECT * FROM doc.table_cell WHERE table_id=%s ORDER BY r,c",
                    (t["id"],),
                ),
            )
            for t in tables
        }

    def prepare_index(self, reading_id, config):
        validate(
            "internal-ports",
            dict(reading_id=str(reading_id), **config),
            "IndexReadingRequest",
        )
        if (config["embedding_model"], config["model_revision"]) != (
            self.embedder.model,
            self.embedder.revision,
        ):
            raise ValueError("embedding model revision mismatch")
        if config["keyword_engine"] != self.keyword_engine():
            raise ValueError("keyword engine differs from qualified database")
        readings = self._rows(
            "SELECT status,role FROM core.reading WHERE id=%s", (reading_id,)
        )
        if (
            not readings
            or readings[0]["status"] != "published"
            or readings[0]["role"] == "inference"
        ):
            raise ValueError("index requires published document reading")
        passages = self._rows(
            "SELECT * FROM doc.passage WHERE reading_id=%s ORDER BY ordinal",
            (reading_id,),
        )
        chunks = chunk_passages(passages, tables=self._tables(reading_id))
        existing = {
            str(x["chunk_id"]): x
            for x in self._rows(
                "SELECT e.chunk_id,e.input_digest,e.state FROM doc.chunk_embedding e JOIN doc.chunk c ON c.id=e.chunk_id WHERE c.reading_id=%s AND e.model=%s AND e.model_revision=%s",
                (reading_id, self.embedder.model, self.embedder.revision),
            )
        }
        embeddings, failures = [], []
        for chunk in chunks:
            digest = hashlib.sha256(chunk["search_text"].encode()).hexdigest()
            old = existing.get(chunk["id"])
            if old:
                if old["input_digest"] != digest or old["state"] != "ready":
                    raise ValueError("immutable embedding identity conflict")
                continue
            try:
                values = self.embedder.encode([chunk["search_text"]])
                if len(values) != 1:
                    raise ValueError("embedding batch size mismatch")
                vector = checked_vector(values[0])
            except Exception:  # noqa: BLE001 -- isolate local inference, sanitize source text
                # Do not preserve failed rows: the append-only key must remain
                # available to a successful retry. Text stays keyword-searchable.
                failures.append(
                    {
                        "id": chunk["id"],
                        "code": "EMBEDDING_UNAVAILABLE",
                        "detail": "Local dense encoding failed; retry this reading.",
                    }
                )
                continue
            embeddings.append(
                {
                    "chunk_id": chunk["id"],
                    "model": self.embedder.model,
                    "model_revision": self.embedder.revision,
                    "dimension": self.embedder.dimension,
                    "input_digest": digest,
                    "vec": json.dumps(vector, allow_nan=False),
                    "state": "ready",
                }
            )
        return {
            "reading_id": str(reading_id),
            "config": dict(config),
            "chunks": chunks,
            "embeddings": embeddings,
            "failures": failures,
        }

    def _publish_shadow_index(self, prepared, *, connection=None, writer_role=None):
        writer = connection or self.connection
        if (
            writer.autocommit
            and writer.info.transaction_status == TransactionStatus.IDLE
        ):
            raise ValueError("search publication requires an explicit transaction")
        reading = prepared["reading_id"]
        # Serialize all revisions for a reading, so shared chunks appear once.
        writer.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
            ("doc-search:" + reading,),
        )
        old = {
            str(x["id"]): x
            for x in self._rows(
                "SELECT * FROM doc.chunk WHERE reading_id=%s", (reading,)
            )
        }
        keys = {
            (str(x["chunk_id"]), x["model"], x["model_revision"])
            for x in self._rows(
                "SELECT e.chunk_id,e.model,e.model_revision FROM doc.chunk_embedding e JOIN doc.chunk c ON c.id=e.chunk_id WHERE c.reading_id=%s",
                (reading,),
            )
        }
        rows = {"chunks": [], "chunk_passages": [], "chunk_embeddings": []}
        for chunk in prepared["chunks"]:
            existing = old.get(chunk["id"])
            if existing:
                if any(
                    str(existing[k]) != str(chunk[k])
                    for k in (
                        "search_text",
                        "document_id",
                        "language",
                        "heading_path",
                        "ordinal",
                        "token_count",
                    )
                ):
                    raise ValueError("immutable chunk identity conflict")
                continue
            rows["chunks"].append({k: v for k, v in chunk.items() if k != "links"})
            rows["chunk_passages"].extend(
                dict(chunk_id=chunk["id"], **link) for link in chunk["links"]
            )
        rows["chunk_embeddings"] = [
            e
            for e in prepared["embeddings"]
            if (e["chunk_id"], e["model"], e["model_revision"]) not in keys
        ]
        with publication_role(writer, writer_role):
            CanonicalWriter(writer).append_search(reading, rows)
        result = {
            "chunks": len(prepared["chunks"]),
            "embeddings": len(prepared["chunks"]) - len(prepared["failures"]),
            "failures": prepared["failures"],
            "keyword_engine": prepared["config"]["keyword_engine"],
        }
        return validate("internal-ports", result, "IndexReadingResult")

    def publish_index(self, prepared, *, connection=None, writer_role=None):
        writer = connection or self.connection
        self._require_transaction(writer)
        if (
            self._rows(
                "SELECT role FROM core.reading WHERE id=%s", (prepared["reading_id"],)
            )[0]["role"]
            == "shadow"
        ):
            return self._publish_shadow_index(
                prepared, connection=writer, writer_role=writer_role
            )
        from railway_engine.documents.publication.families import reading_generations
        from railway_engine.documents.publication.indexing import GenerationIndexer
        from railway_engine.storage import Storage

        document, passages, tables = reading_generations(
            self.connection, prepared["reading_id"]
        )
        vectors = {
            c["search_text"]: json.loads(e["vec"])
            for c in prepared["chunks"]
            for e in prepared["embeddings"]
            if e["chunk_id"] == c["id"]
        }
        original = self.embedder

        class PreparedEmbedder:
            model, revision, dimension = (
                original.model,
                original.revision,
                original.dimension,
            )

            def encode(self, texts):
                return [vectors[text] for text in texts]

        root = self.storage.root if self.storage else os.environ["RAIL_RAW_ROOT"]
        with publication_role(writer, writer_role):
            result = GenerationIndexer(
                writer, Storage(root, writer), embedder=PreparedEmbedder()
            ).index_generation(document, passages, tables, prepared["config"])
        with writer.cursor(row_factory=dict_row) as cur:
            generation = cur.execute(
                "SELECT body FROM raw.manifest WHERE sha256=%s",
                (result["generation_sha"],),
            ).fetchone()["body"]
        prepared["published_chunk_ids"] = [m["id"] for m in generation["members"]]
        return {k: v for k, v in result.items() if k != "generation_sha"}

    @staticmethod
    def _require_transaction(writer):
        if (
            writer.autocommit
            and writer.info.transaction_status == TransactionStatus.IDLE
        ):
            raise ValueError("search publication requires an explicit transaction")

    def index_reading(self, reading_id, config, *, connection=None, writer_role=None):
        self._require_transaction(connection or self.connection)
        if (
            self._rows("SELECT role FROM core.reading WHERE id=%s", (reading_id,))[0][
                "role"
            ]
            == "shadow"
        ):
            return self._publish_shadow_index(
                self.prepare_index(reading_id, config),
                connection=connection,
                writer_role=writer_role,
            )
        from railway_engine.documents.publication.families import reading_generations
        from railway_engine.documents.publication.indexing import GenerationIndexer
        from railway_engine.storage import Storage

        document, passages, tables = reading_generations(self.connection, reading_id)
        writer = connection or self.connection
        root = self.storage.root if self.storage else os.environ["RAIL_RAW_ROOT"]
        with publication_role(writer, writer_role):
            result = GenerationIndexer(
                writer, Storage(root, writer), embedder=self.embedder
            ).index_generation(document, passages, tables, config)
        return {k: v for k, v in result.items() if k != "generation_sha"}

    def _scope(
        self,
        *,
        document_id=None,
        project_id=None,
        language=None,
        doc_type=None,
        date_from=None,
        date_to=None,
    ):
        conditions = [
            "d.display <> 'link_only'",
            "d.retention <> 'metadata_only'",
            "c.reading_id=ANY(%s::uuid[])",
            "c.id IN (SELECT id FROM agent_v.chunks)",
            "EXISTS (SELECT FROM admin.v_storage s WHERE s.sha256=d.artifact_sha AND s.state='present')",
        ]
        params = [self._active_readings()]
        for key, value in (("document_id", document_id), ("project_id", project_id)):
            if value is not None:
                UUID(value)
        if document_id:
            conditions.append("c.document_id=%s")
            params.append(document_id)
        if project_id:
            # Accepted about-links from citable claims identify the document.
            # An unreviewed mention or a model-supplied URL never establishes scope.
            subjects = [
                r["subject_id"]
                for r in self._evidence_rows(
                    "SELECT subject_id FROM agent_v.assertions WHERE object_id=%s AND predicate='about' AND number_eligible",
                    (project_id,),
                )
            ]
            conditions.append("""EXISTS (SELECT 1 FROM fact.claim cl
              JOIN doc.passage p ON p.id=cl.passage_id
              WHERE cl.id=ANY(%s::uuid[]) AND p.document_id=c.document_id AND p.reading_id=c.reading_id)""")
            params.append(subjects)
        if language is not None:
            if language not in CONFIGS:
                raise ValueError("unsupported language")
            conditions.append("c.language=%s")
            params.append(language)
        if doc_type is not None:
            if doc_type in {"annual_report", "plan", "announcement"}:
                raise SearchError(
                    "DOCUMENT_TYPE_UNAVAILABLE: stored metadata does not distinguish this type"
                )
            kinds = {
                "audit_report": "audit_report",
                "news": "news_article",
                "procurement_notice": "procurement_notice",
                "other": "transcription",
            }
            if doc_type not in kinds:
                raise ValueError("unsupported doc_type")
            conditions.append("d.doc_type=%s")
            params.append(kinds[doc_type])
        if date_from:
            conditions.append("lower(d.issued_period)>=%s")
            params.append(date.fromisoformat(date_from))
        if date_to:
            conditions.append("lower(d.issued_period)<=%s")
            params.append(date.fromisoformat(date_to))
        if date_from and date_to and date_from > date_to:
            raise ValueError("date range reversed")
        return " AND ".join(conditions), params

    def retrieval_lists(self, query, **filters):
        if (
            not isinstance(query, str)
            or not 1 <= len(query) <= 240
            or not query.strip()
        ):
            raise ValueError("query must be 1..240 characters")
        if self.manifest_sha is not None:
            vector = None
            if self.embedder is not None:
                try:
                    values = checked_vector(self.embedder.encode([query])[0])
                    vector = Jsonb(
                        dict(
                            model=self.embedder.model,
                            revision=self.embedder.revision,
                            values=values,
                        )
                    )
                except (
                    Exception
                ):  # offline embedding failure retains frozen lexical search
                    pass
            return self.connection.execute(
                "SELECT agent_v.manifest_search(%s,%s,%s,%s)",
                (
                    Jsonb(self.context),
                    self.manifest_sha,
                    Jsonb(dict(query=query, limit=50, **filters)),
                    vector,
                ),
            ).fetchone()[0]
        scope, params = self._scope(**filters)
        engine = self.keyword_engine()
        base = " FROM doc.chunk c JOIN doc.document d ON d.id=c.document_id "
        keyword_scores = []
        text = literal_query(query)
        if text and not self.guard.identifier_only:
            for cfg in (*CONFIGS.values(), "simple"):
                if engine == "builtin":
                    found = self._rows(
                        "SELECT c.id,ts_rank_cd(c.lex,websearch_to_tsquery(%s::regconfig,%s),32) AS score"
                        + base
                        + " WHERE "
                        + scope
                        + " AND c.search_cfg=%s::regconfig AND c.lex @@ websearch_to_tsquery(%s::regconfig,%s) ORDER BY score DESC,c.id LIMIT 50",
                        [cfg, text, *params, cfg, cfg, text],
                    )
                else:
                    # DA/DB qualify and create the partial index for this cfg.
                    # Index binding avoids pg_textsearch guessing among languages.
                    found = self._rows(
                        "SELECT c.id,-(c.search_text <@> to_bm25query(%s,%s)) AS score"
                        + base
                        + " WHERE "
                        + scope
                        + " AND c.search_cfg=%s::regconfig ORDER BY score DESC,c.id LIMIT 50",
                        [query, "doc.chunk_bm25_" + cfg, *params, cfg],
                    )
                keyword_scores.extend(found)
        language_ids = [
            str(x["id"])
            for x in sorted(keyword_scores, key=lambda x: (-x["score"], str(x["id"])))
        ][:50]
        simple = literal_query(unaccent(query))
        identifiers = (
            self._rows(
                """SELECT c.id,max(ts_rank_cd(to_tsvector('simple',p.text_unaccented),websearch_to_tsquery('simple',%s),32)) AS score"""
                + base
                + " JOIN doc.chunk_passage cp ON cp.chunk_id=c.id JOIN doc.passage p ON p.id=cp.passage_id WHERE "
                + scope
                + " AND p.display<>'link_only' AND p.retention<>'metadata_only' AND to_tsvector('simple',p.text_unaccented) @@ websearch_to_tsquery('simple',%s) GROUP BY c.id ORDER BY score DESC,c.id LIMIT 50",
                [simple, *params, simple],
            )
            if simple
            else []
        )
        keyword = self.guard.keyword_candidates(
            language_ids, [str(x["id"]) for x in identifiers]
        )
        vector, failures = [], []
        try:
            vec = json.dumps(
                checked_vector(self.embedder.encode([query])[0]), allow_nan=False
            )
        except Exception:  # noqa: BLE001 -- keyword search survives local model failures
            failures.append("QUERY_EMBEDDING_UNAVAILABLE")
        else:
            # Exact revision/dimension predicates are mandatory even without HNSW.
            vector = [
                str(x["id"])
                for x in self._rows(
                    "SELECT c.id"
                    + base
                    + " JOIN doc.chunk_embedding e ON e.chunk_id=c.id WHERE "
                    + scope
                    + " AND e.state='ready' AND e.model=%s AND e.model_revision=%s AND e.dimension=1024 ORDER BY e.vec::public.vector(1024) <=> %s::public.vector(1024),c.id LIMIT 50",
                    [*params, self.embedder.model, self.embedder.revision, vec],
                )
            ]
        count = self._rows(
            "SELECT count(DISTINCT c.document_id) AS n" + base + " WHERE " + scope,
            params,
        )[0]["n"]
        return {
            "keyword": keyword,
            "vector": vector,
            "merged": reciprocal_rank_fusion(keyword, vector),
            "keyword_engine": engine,
            "documents_considered": count,
            "failures": failures,
        }

    def passage_ids(self, chunks):
        if not chunks:
            return []
        if self.manifest_sha is not None:
            rows = self._manifest_rows("chunks", chunks)
            order = {key: n for n, key in enumerate(chunks)}
            rows.sort(key=lambda row: order[str(row["id"])])
            return list(
                dict.fromkeys(
                    str(p["passage_id"])
                    for row in rows
                    for p in sorted(row["passages"], key=lambda p: p["ordinal"])
                )
            )
        rows = self._rows(
            "SELECT cp.chunk_id,cp.passage_id,cp.ordinal FROM doc.chunk_passage cp JOIN doc.chunk c ON c.id=cp.chunk_id WHERE cp.chunk_id=ANY(%s::uuid[]) AND c.reading_id=ANY(%s::uuid[]) AND c.id IN (SELECT id FROM agent_v.chunks)",
            (chunks, self._active_readings()),
        )
        order = {key: i for i, key in enumerate(chunks)}
        return list(
            dict.fromkeys(
                str(x["passage_id"])
                for x in sorted(
                    rows, key=lambda x: (order[str(x["chunk_id"])], x["ordinal"])
                )
            )
        )

    def _passages(self, ids):
        if self.manifest_sha is not None:
            return self._manifest_rows("passages", ids)
        return self._rows(
            """SELECT p.*,pg.width_pt,pg.height_pt,pg.status AS page_status,
            d.title,d.issuer_label,lower(d.issued_period) AS issued_date,
            e.selector,d.display AS document_display,d.retention AS document_retention,
            s.state AS source_state
            FROM doc.passage p JOIN doc.document d ON d.id=p.document_id
            JOIN raw.evidence e ON e.id=p.evidence_id
            JOIN admin.v_storage s ON s.sha256=d.artifact_sha
            LEFT JOIN doc.page pg ON (pg.reading_id,pg.page_no)=(p.reading_id,p.page_no)
            WHERE p.id=ANY(%s::uuid[]) AND p.reading_id=ANY(%s::uuid[]) AND p.id IN (SELECT id FROM agent_v.passages)""",
            (ids, self._active_readings()),
        )

    def search_passages(
        self,
        query,
        document_id=None,
        project_id=None,
        language=None,
        doc_type=None,
        date_from=None,
        date_to=None,
        limit=20,
        cursor=None,
        as_of=None,
        page=None,
    ):
        if page is not None:
            if (self.manifest_sha is None or document_id is None or type(page) is not int or page<1
                    or query.strip() or any(x is not None for x in
                    (project_id,language,doc_type,date_from,date_to,cursor,as_of))
                    or type(limit) is not int or not 1<=limit<=20):
                raise ValueError("Page browsing requires a frozen document, empty query and no filters")
            ids = self.connection.execute(
                "SELECT agent_v.manifest_page_ids(%s,%s,%s,%s,%s)",
                (Jsonb(self.context),self.manifest_sha,document_id,page,limit),
            ).fetchone()[0]
            rows = {str(p["id"]):p for p in self._passages(ids)}
            return validate("document-read",dict(
                hits=[project_hit(rows[str(key)],"builtin") for key in ids if str(key) in rows],
                documents_considered=1,fetch_candidates=[],keyword_engine="builtin"),"SearchResult")
        if as_of is not None:
            raise ValueError("as_of is deferred; only null is supported")
        if cursor is not None:
            raise ValueError("paging is owned by the stored result handle")
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("limit must be 1..20")
        lists = self.retrieval_lists(
            query,
            document_id=document_id,
            project_id=project_id,
            language=language,
            doc_type=doc_type,
            date_from=date_from,
            date_to=date_to,
        )
        ids = self.passage_ids(lists["merged"])
        passages = {
            str(p["id"]): p
            for start in range(0, len(ids), 256)
            for p in self._passages(ids[start : start + 256])
        }
        if self.manifest_sha is not None and passages:
            # Chunks contain many PDF lines. Rank their authorized passages
            # before applying the preview bound, so early unrelated lines cannot
            # hide the matching line. Scoring reads only already-frozen text.
            rows = self._rows(
                """SELECT p.id,(SELECT count(*)
                    FROM unnest(tsvector_to_array(to_tsvector(p.cfg::regconfig,%s))) q(term)
                    WHERE EXISTS(SELECT FROM unnest(tsvector_to_array(
                        to_tsvector(p.cfg::regconfig,p.text))) d(term)
                        WHERE left(d.term,char_length(q.term))=q.term)
                ) AS score
                FROM jsonb_to_recordset(%s) AS p(id text,cfg text,text text)""",
                (query, Jsonb([
                    dict(id=key, cfg=CONFIGS.get(p["language"], "simple"), text=p["text"])
                    for key, p in passages.items() if p["strength"] != "generated"
                ])),
            )
            scores = {row["id"]: row["score"] for row in rows}
            original_order = {key: n for n, key in enumerate(ids)}
            ids.sort(key=lambda key: (
                -scores.get(key, 0),
                (passages[key].get("page_no") or 0) if scores.get(key, 0) > 0 else 0,
                original_order[key],
            ))
            # A contents page may repeat an acronym on many separate lines.
            # At equal term coverage, show another page before another hit
            # from that page so the bounded preview can include its definition.
            page_counts, page_round = {}, {}
            for key in ids:
                p = passages[key]
                group = (scores.get(key, 0), p["document_id"], p["reading_id"], p["page_no"])
                page_round[key] = page_counts.get(group, 0) if scores.get(key, 0) > 0 else 0
                page_counts[group] = page_counts.get(group, 0) + 1
            ids.sort(key=lambda key: (-scores.get(key, 0), page_round[key],
                                     (passages[key].get("page_no") or 0) if scores.get(key, 0) > 0 else 0,
                                     original_order[key]))
            anchors = [key for key in ids if scores.get(key, 0) > 0][:limit]
            neighbors = self.connection.execute(
                "SELECT agent_v.manifest_neighbors(%s,%s,%s::uuid[])",
                (Jsonb(self.context), self.manifest_sha, anchors),
            ).fetchone()[0]
            passages.update((str(p["id"]), p) for p in neighbors)
            # PDF extraction often stores a label and its value on separate
            # lines. Retain the next authorized line on the same page; it has
            # its own identity and must still be read and quoted separately.
            by_position = {
                (p["document_id"], p["reading_id"], p["page_no"], p["ordinal"]): key
                for key, p in passages.items()
            }
            ordered = []
            for key in ids:
                ordered.append(key)
                if scores.get(key, 0) > 0:
                    p = passages[key]
                    following = by_position.get((p["document_id"], p["reading_id"],
                                                 p["page_no"], p["ordinal"] + 1))
                    if following is not None:
                        ordered.append(following)
            ids = list(dict.fromkeys(ordered))
        hits = [
            project_hit(passages[key], lists["keyword_engine"])
            for key in ids
            if key in passages
            and passages[key]["display"] != "link_only"
            and passages[key]["retention"] != "metadata_only"
        ][:limit]
        return validate(
            "document-read",
            {
                "hits": hits,
                "documents_considered": lists["documents_considered"],
                "fetch_candidates": [],
                "keyword_engine": lists["keyword_engine"],
            },
            "SearchResult",
        )

    def read_passage(self, passage_id, offset=0, max_chars=1500):
        UUID(passage_id)
        rows = self._passages([passage_id])
        if not rows:
            raise SearchError("PASSAGE_NOT_FOUND")
        p = rows[0]
        if p["source_state"] != "present":
            raise SearchError("DOCUMENT_NOT_STORED")
        if (
            p["document_display"] == "link_only"
            or p["document_retention"] == "metadata_only"
        ):
            raise SearchError("TEXT_UNAVAILABLE")
        return project_passage(p, offset, max_chars)
