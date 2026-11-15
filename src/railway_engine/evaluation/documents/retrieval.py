"""Passage judgments over exactly the visible, deduplicated top ten."""

from time import monotonic
from .metrics import count

LEGS = ("keyword", "vector", "merged")


def served_ids(ids, rows):
    return [
        i
        for i in dict.fromkeys(ids)
        if i in rows
        and rows[i]["display"] != "link_only"
        and rows[i]["retention"] != "metadata_only"
    ][:10]


def score_retrieval(questions, rankings):
    rows = []
    for q in questions:
        ranked = rankings.get(q["id"], {})
        groups = q["required_passage_groups"]
        hits = {
            leg: bool(groups)
            and all(set(g) & set(ranked.get(leg, [])[:10]) for g in groups)
            for leg in LEGS
        }
        failures = ranked.get("failures", [])
        rows.append(
            dict(
                id=q["id"],
                language=q["language"],
                **hits,
                qualified=all(hits.values()) and not failures,
                failures=failures,
                rankings={leg: ranked.get(leg, [])[:10] for leg in LEGS},
            )
        )
    return dict(
        questions=rows,
        **{leg: count(sum(r[leg] for r in rows), len(rows)) for leg in LEGS},
    )


def measure(service, questions, reading_ids, *, deadline, cancel):
    """Inference precedes a bounded repeatable-read snapshot; a moving corpus fails closed."""
    if service.evidence_connection is not service.connection:
        raise ValueError("snapshot requires one database connection")
    original = service.embedder
    vectors = {}
    for q in questions:
        if cancel():
            raise InterruptedError("cancelled")
        if monotonic() >= deadline:
            raise TimeoutError("retrieval deadline")
        try:
            vectors[q["query"]] = original.encode([q["query"]])
        except Exception:
            vectors[q["query"]] = None

    class FrozenEmbedder:
        model, revision = original.model, original.revision

        def encode(self, texts):
            result = vectors[texts[0]]
            if result is None:
                raise ValueError("query embedding unavailable")
            return result

    connection = service.connection
    result = {}
    with connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        connection.execute(
            "SELECT set_config('statement_timeout',%s,true)",
            (str(max(1, int((deadline - monotonic()) * 1000))),),
        )
        active = sorted(map(str, service._active_readings()))
        if active != sorted(reading_ids):
            raise ValueError("frozen corpus mismatch")
        service.embedder = FrozenEmbedder()
        try:
            for q in questions:
                if cancel():
                    raise InterruptedError("cancelled")
                if monotonic() >= deadline:
                    raise TimeoutError("retrieval deadline")
                ranking = service.retrieval_lists(q["query"], **q.get("filters", {}))
                measured = dict(
                    keyword_engine=ranking["keyword_engine"],
                    failures=ranking["failures"],
                )
                for leg in LEGS:
                    ids = service.passage_ids(ranking[leg])
                    rows = (
                        {str(r["id"]): r for r in service._passages(ids)} if ids else {}
                    )
                    measured[leg] = served_ids(ids, rows)
                result[q["id"]] = measured
        finally:
            service.embedder = original
    return result
