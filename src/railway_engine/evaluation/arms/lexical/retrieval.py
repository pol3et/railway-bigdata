"""Builtin keyword ranking through granted views in one short frozen snapshot."""

import json
import time

from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from railway_engine.calculations.contracts import validator
from railway_engine.documents.search.projection import project_passage
from railway_engine.documents.search.service import literal_query, unaccent
from railway_engine.review import digest

from .prompt import FINISHING_RESERVE, MAX_PASSAGE_CHARS, MAX_QUERY_CHARS, TOP_K
from .types import Retrieved


# Keep each authenticated membership join within the short SQL statement cap.
# Every batch still carries the complete admitted corpus, never a new allowlist.
PASSAGE_BATCH_SIZE = 512


def retrieve(connection, query, pins, *, deadline, cancel):
    if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS:
        raise ValueError("INVALID_INPUT")

    def remaining():
        seconds = deadline - time.monotonic() - FINISHING_RESERVE
        if cancel.is_set() or seconds <= 0:
            raise TimeoutError("retrieval deadline or cancellation")
        return max(1, min(3000, int(seconds * 1000)))

    remaining()
    if pins.scope is None:
        raise ValueError("CORPUS_MISMATCH: admitted evaluation scope required")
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
            passages = []
            scope_context = Jsonb(json.loads(pins.scope.context_json))
            # Authenticate even an empty corpus through the same scoped port.
            for offset in range(0, max(1, len(pins.passage_ids)), PASSAGE_BATCH_SIZE):
                batch = list(pins.passage_ids[offset:offset + PASSAGE_BATCH_SIZE])
                passages.extend(rows(
                    """WITH selected_passages AS MATERIALIZED (
                    SELECT * FROM agent_v.passages WHERE id=ANY(%s::uuid[]) AND reading_id=ANY(%s::uuid[])
                    ), selected_evidence AS MATERIALIZED (
                    SELECT * FROM agent_v.passage_evidence(%s,%s,%s::uuid[])
                    ), selected_pages AS MATERIALIZED (
                    SELECT * FROM agent_v.pages WHERE reading_id=ANY(%s::uuid[])
                    ) SELECT p.*,pg.width_pt,pg.height_pt,e.selector,
                    e.retention AS evidence_retention,e.display AS evidence_display,e.strength AS evidence_strength
                    FROM selected_passages p JOIN selected_evidence e ON e.id=p.evidence_id
                    LEFT JOIN selected_pages pg ON (pg.reading_id,pg.page_no)=(p.reading_id,p.page_no)""",
                    (batch, list(pins.reading_ids), scope_context, pins.scope.corpus_json,
                     batch, list(pins.reading_ids)),
                ))
            if {str(p["id"]) for p in passages} != set(pins.passage_ids):
                raise ValueError("CORPUS_MISMATCH: missing passage")
            eligible_passages = set()
            for p in passages:
                source = pins.sources.get(str(p["evidence_id"]))
                if source is None:
                    raise ValueError("CORPUS_MISMATCH: missing source metadata")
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
                eligible_passages.add(str(p["id"]))
            chunks = rows(
                """WITH selected_chunks AS MATERIALIZED (
                SELECT * FROM agent_v.chunks WHERE reading_id=ANY(%s::uuid[])
                ), selected_links AS MATERIALIZED (
                SELECT * FROM agent_v.chunk_passages WHERE chunk_id IN (SELECT id FROM selected_chunks)
                ) SELECT c.id,c.reading_id,c.search_text,c.search_cfg::text AS search_cfg,c.lex::text AS lex,
                cp.passage_id,cp.ordinal FROM selected_chunks c
                JOIN selected_links cp ON cp.chunk_id=c.id
                ORDER BY c.id,cp.ordinal,cp.passage_id""",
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
                    """SELECT c.id,ts_rank_cd(c.lex::tsvector,websearch_to_tsquery(c.cfg::regconfig,%s),32) AS score
                    FROM unnest(%s::uuid[],%s::text[],%s::text[]) c(id,lex,cfg)
                    WHERE c.lex::tsvector @@ websearch_to_tsquery(c.cfg::regconfig,%s)
                    ORDER BY score DESC,c.id LIMIT 50""",
                    (literal, list(eligible), [v[0]['lex'] for v in eligible.values()],
                     [v[0]['search_cfg'] for v in eligible.values()], literal),
                )
            if eligible and simple:
                text_by_id = {str(p['id']): unaccent(p['text']) for p in passages
                              if str(p['id']) in eligible_passages}
                linked = [(key, text_by_id[str(link['passage_id'])])
                          for key, links in eligible.items() for link in links]
                identifiers = rows(
                    """WITH normalized AS (SELECT * FROM unnest(%s::uuid[],%s::text[]) AS x(id,text))
                    SELECT n.id,max(ts_rank_cd(to_tsvector('simple',n.text),
                    websearch_to_tsquery('simple',%s),32)) AS score
                    FROM normalized n WHERE to_tsvector('simple',n.text)
                    @@ websearch_to_tsquery('simple',%s) GROUP BY n.id ORDER BY score DESC,n.id LIMIT 50""",
                    ([v[0] for v in linked], [v[1] for v in linked], simple, simple),
                )
            ranks = {}
            for hit in [*language, *identifiers]:
                ranks.setdefault(str(hit["id"]), float(hit["score"]))
            ranks = dict(list(ranks.items())[:50])
            selected_ids, seen = [], set()
            for key in ranks:
                for link in eligible[key]:
                    ident = str(link["passage_id"])
                    if ident not in seen:
                        selected_ids.append(ident)
                        seen.add(ident)
    # Validate every fetched source/window after closing the read-only snapshot.
    # Large corpora must not hold a database transaction idle during CPU work.
    projected = {}
    source_validator = validator("schema/stream.schema.json#/$defs/Source")
    for p in passages:
        remaining()
        source = pins.sources[str(p['evidence_id'])]
        source_validator.validate(dict(source))
        if str(p['id']) not in eligible_passages:
            continue
        window = project_passage(p, max_chars=MAX_PASSAGE_CHARS)
        if any(source['locator'][k] != window['locator'][k]
               for k in ('boxes_pt', 'boxes_norm', 'page_size_pt')):
            raise ValueError('CORPUS_MISMATCH: changed locator')
        projected[str(p['id'])] = window
    selected = tuple(projected[ident] for ident in selected_ids[:TOP_K])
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
