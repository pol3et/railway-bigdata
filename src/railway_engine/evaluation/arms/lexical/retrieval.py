"""Builtin keyword ranking through granted views in one short frozen snapshot."""

import time

from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row

from railway_engine.calculations.contracts import validator
from railway_engine.documents.search.projection import project_passage
from railway_engine.documents.search.service import literal_query, unaccent
from railway_engine.review import digest

from .prompt import FINISHING_RESERVE, MAX_PASSAGE_CHARS, MAX_QUERY_CHARS, TOP_K
from .types import Retrieved


def retrieve(connection, query, pins, *, deadline, cancel):
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS:
        raise ValueError("INVALID_INPUT")

    def remaining():
        seconds = deadline - time.monotonic() - FINISHING_RESERVE
        if cancel.is_set() or seconds <= 0:
            raise TimeoutError("retrieval deadline or cancellation")
        return max(1, min(3000, int(seconds * 1000)))

    remaining()
    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError("CORPUS_MISMATCH: retrieval requires an idle connection")
    if len(set(pins.passage_ids)) != len(pins.passage_ids) or len(
        set(pins.reading_ids)
    ) != len(pins.reading_ids):
        raise ValueError("CORPUS_MISMATCH: duplicate pins")
    with connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        with connection.cursor(row_factory=dict_row) as cursor:

            def rows(sql, params=()):
                timeout = str(remaining())
                cursor.execute(
                    "SELECT set_config('statement_timeout',%s,true),set_config('lock_timeout',%s,true)",
                    (timeout, timeout),
                )
                cursor.execute(sql, params)
                result = cursor.fetchall()
                remaining()
                return result

            active = {
                str(r["id"]) for r in rows("SELECT id FROM agent_v.document_readings()")
            }
            if not set(pins.reading_ids) <= active:
                raise ValueError("CORPUS_MISMATCH: missing reading")
            passages = rows(
                """SELECT p.*,pg.width_pt,pg.height_pt,e.selector,
                e.retention AS evidence_retention,e.display AS evidence_display,e.strength AS evidence_strength
                FROM agent_v.passages p JOIN agent_v.evidence e ON e.id=p.evidence_id
                LEFT JOIN agent_v.pages pg ON (pg.reading_id,pg.page_no)=(p.reading_id,p.page_no)
                WHERE p.id=ANY(%s::uuid[]) AND p.reading_id=ANY(%s::uuid[])""",
                (list(pins.passage_ids), list(pins.reading_ids)),
            )
            if {str(p["id"]) for p in passages} != set(pins.passage_ids):
                raise ValueError("CORPUS_MISMATCH: missing passage")
            eligible_passages, projected = set(), {}
            for p in passages:
                source = pins.sources.get(str(p["evidence_id"]))
                if source is None:
                    raise ValueError("CORPUS_MISMATCH: missing source metadata")
                validator("schema/stream.schema.json#/$defs/Source").validate(
                    dict(source)
                )
                if (
                    source["evidence_id"] != str(p["evidence_id"])
                    or source["kind"] != "passage"
                    or any(
                        source[k] != p[k] or source[k] != p["evidence_" + k]
                        for k in ("retention", "display", "strength")
                    )
                    or source["locator"]["selector"] != p["selector"]
                    or source["locator"]["page"] != p["page_no"]
                ):
                    raise ValueError("CORPUS_MISMATCH: changed source metadata")
                if (
                    p["display"] == "link_only"
                    or p["retention"] == "metadata_only"
                    or p["strength"] == "generated"
                ):
                    continue
                window = project_passage(p, max_chars=MAX_PASSAGE_CHARS)
                if any(
                    source["locator"][k] != window["locator"][k]
                    for k in ("boxes_pt", "boxes_norm", "page_size_pt")
                ):
                    raise ValueError("CORPUS_MISMATCH: changed locator")
                eligible_passages.add(str(p["id"]))
                projected[str(p["id"])] = window
            chunks = rows(
                """SELECT c.id,c.reading_id,c.search_text,c.search_cfg::text AS search_cfg,
                cp.passage_id,cp.ordinal FROM agent_v.chunks c
                JOIN agent_v.chunk_passages cp ON cp.chunk_id=c.id
                WHERE c.reading_id=ANY(%s::uuid[]) ORDER BY c.id,cp.ordinal,cp.passage_id""",
                (list(pins.reading_ids),),
            )
            grouped = {}
            for c in chunks:
                key = str(c["id"])
                grouped.setdefault(key, []).append(c)
            eligible = {
                key: links
                for key, links in grouped.items()
                if all(str(c["passage_id"]) in eligible_passages for c in links)
            }
            manifest = [
                {
                    "chunk_id": key,
                    "reading_id": str(links[0]["reading_id"]),
                    "search_cfg": links[0]["search_cfg"],
                    "text_sha256": digest(links[0]["search_text"]),
                    "links": [
                        {"passage_id": str(c["passage_id"]), "ordinal": c["ordinal"]}
                        for c in links
                    ],
                }
                for key, links in eligible.items()
            ]
            language, identifiers = [], []
            literal, simple = literal_query(query), literal_query(unaccent(query))
            if eligible and literal:
                # A global top fifty is identical to merging each config's top
                # fifty and taking fifty; the UUID closes ties deterministically.
                language = rows(
                    """SELECT c.id,ts_rank_cd(c.lex,websearch_to_tsquery(c.search_cfg,%s),32) AS score
                    FROM agent_v.chunks c WHERE c.id=ANY(%s::uuid[])
                    AND c.lex @@ websearch_to_tsquery(c.search_cfg,%s)
                    ORDER BY score DESC,c.id LIMIT 50""",
                    (literal, list(eligible), literal),
                )
            if eligible and simple:
                identifier_ids = [
                    str(p["id"]) for p in passages if str(p["id"]) in eligible_passages
                ]
                identifier_text = [
                    unaccent(p["text"])
                    for p in passages
                    if str(p["id"]) in eligible_passages
                ]
                identifiers = rows(
                    """WITH normalized AS (SELECT * FROM unnest(%s::uuid[],%s::text[]) AS x(id,text))
                    SELECT c.id,max(ts_rank_cd(to_tsvector('simple',n.text),
                    websearch_to_tsquery('simple',%s),32)) AS score
                    FROM agent_v.chunks c JOIN agent_v.chunk_passages cp ON cp.chunk_id=c.id
                    JOIN agent_v.passages p ON p.id=cp.passage_id JOIN normalized n ON n.id=p.id
                    WHERE c.id=ANY(%s::uuid[]) AND to_tsvector('simple',n.text)
                    @@ websearch_to_tsquery('simple',%s) GROUP BY c.id ORDER BY score DESC,c.id LIMIT 50""",
                    (identifier_ids, identifier_text, simple, list(eligible), simple),
                )
            ranks = {}
            for hit in [*language, *identifiers]:
                ranks.setdefault(str(hit["id"]), float(hit["score"]))
            ranks = dict(list(ranks.items())[:50])
            selected, seen = [], set()
            for key in ranks:
                for link in eligible[key]:
                    ident = str(link["passage_id"])
                    if ident not in seen:
                        selected.append(projected[ident])
                        seen.add(ident)
            selected = tuple(selected[:TOP_K])
            projection = digest(
                {
                    "corpus_sha256": pins.corpus_sha256,
                    "eligible_chunks": manifest,
                    "keyword_engine": "builtin",
                    "query": query,
                    "ranked_chunks": list(ranks.items()),
                    "windows": list(selected),
                }
            )
    remaining()
    return Retrieved(
        selected, tuple(ranks), tuple(ranks.values()), projection, tuple(eligible)
    )
