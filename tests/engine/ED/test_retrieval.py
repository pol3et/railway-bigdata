import pytest


def test_top_ten_groups_and_no_support():
    from railway_engine.evaluation.documents.retrieval import score_retrieval

    questions = [
        dict(id="q", language="en", required_passage_groups=[["p10", "alt"], ["p1"]])
    ]
    ranked = {
        leg: ["p" + str(i) for i in range(1, 12)]
        for leg in ["keyword", "vector", "merged"]
    }
    result = score_retrieval(questions, {"q": ranked})
    assert result["questions"][0]["qualified"]
    questions[0]["required_passage_groups"].append(["p11"])
    assert not score_retrieval(questions, {"q": ranked})["questions"][0]["qualified"]
    assert score_retrieval([], {})["merged"]["value"] is None


def test_duplicates_hidden_and_vector_failure_retained():
    from railway_engine.evaluation.documents.retrieval import (
        served_ids,
        score_retrieval,
    )

    rows = {
        "h": dict(display="link_only", retention="original_bytes"),
        "a": dict(display="full", retention="original_bytes"),
    }
    assert served_ids(["h"] * 12 + ["a"] * 3, rows) == ["a"]
    q = [dict(id="q", language="hu", required_passage_groups=[["a"]])]
    r = score_retrieval(
        q,
        {
            "q": dict(
                keyword=["a"],
                vector=[],
                merged=["a"],
                failures=["QUERY_EMBEDDING_UNAVAILABLE"],
            )
        },
    )
    assert r["vector"]["numerator"] == 0 and r["vector"]["denominator"] == 1
    assert not r["questions"][0]["qualified"]


from db.tests.ED.test_permissions import database, seeded, config, make_draft


def test_frozen_snapshot_excludes_concurrent_publication(seeded):
    from time import monotonic
    from uuid import uuid4
    from psycopg.pq import TransactionStatus
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
    import psycopg
    from railway_engine.documents.search.service import SearchService
    from railway_engine.evaluation.documents.retrieval import measure

    with psycopg.connect(
        seeded["dsn"], autocommit=True, row_factory=dict_row
    ) as connection:

        class Embedder:
            model = "synthetic"
            revision = "1"

            def encode(self, texts):
                assert connection.info.transaction_status == TransactionStatus.IDLE
                return [[1.0] + [0.0] * 1023]

        service = SearchService(connection, embedder=Embedder())
        frozen = list(map(str, service._active_readings()))
        old = service.retrieval_lists
        observed = []

        def during(query, **filters):
            assert (
                connection.execute("SHOW transaction_isolation").fetchone()[
                    "transaction_isolation"
                ]
                == "repeatable read"
            )
            assert (
                connection.execute("SHOW transaction_read_only").fetchone()[
                    "transaction_read_only"
                ]
                == "on"
            )
            seeded["db"].execute(
                "INSERT INTO core.reading SELECT (jsonb_populate_record(NULL::core.reading,to_jsonb(r.*)||%s)).* FROM core.reading r WHERE id=%s",
                (
                    Jsonb(
                        dict(
                            id=str(uuid4()),
                            config_digest=uuid4().hex * 2,
                            processor_version=uuid4().hex,
                        )
                    ),
                    frozen[0],
                ),
            )
            observed.extend(map(str, service._active_readings()))
            return old(query, **filters)

        service.retrieval_lists = during
        questions = [
            dict(
                id="q",
                query="rail",
                language="en",
                required_passage_groups=[["missing"]],
            )
        ]
        result = measure(
            service, questions, frozen, deadline=monotonic() + 5, cancel=lambda: False
        )
        assert observed == frozen and set(result["q"]) == {
            "keyword",
            "vector",
            "merged",
            "keyword_engine",
            "failures",
        }
        with pytest.raises(ValueError, match="corpus"):
            measure(
                service,
                questions,
                frozen,
                deadline=monotonic() + 5,
                cancel=lambda: False,
            )
