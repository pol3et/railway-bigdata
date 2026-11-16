"""TED coverage must count every discovered publication, including unsupported ones."""

import pytest
from railway_engine.acquisition.projects.notices import search_page


def test_legacy_only_is_not_empty_and_reconciles_by_publication_year():
    coverage = {}
    refs, more = search_page(
        dict(
            totalNoticeCount=2,
            notices=[
                {"publication-number": "1-2022"},
                {"publication-number": "2-2023"},
            ],
        ),
        page=1,
        coverage=coverage,
    )
    assert refs == [] and not more
    for year in ("2022", "2023"):
        assert coverage["periods"][year] == dict(
            eligible=1,
            current_format=0,
            parsed=0,
            unsupported_format=1,
            failed=0,
            pending=0,
        )


def test_mixed_repeated_pages_preserve_counts():
    c = {}
    rows = [
        {"publication-number": "1-2023"},
        {"publication-number": "2-2023", "notice-subtype": "29"},
    ]
    refs, _ = search_page(
        dict(totalNoticeCount=4, notices=rows), page=1, limit=2, coverage=c
    )
    again, _ = search_page(
        dict(totalNoticeCount=4, notices=rows), page=2, limit=2, coverage=c
    )
    assert len(refs) == 1 and again == []
    assert c["periods"]["2023"] == dict(
        eligible=2,
        current_format=1,
        parsed=0,
        unsupported_format=1,
        failed=0,
        pending=1,
    )


def test_unknown_format_accounts_failure_before_refusing():
    c = {}
    with pytest.raises(ValueError):
        search_page(
            dict(
                totalNoticeCount=1,
                notices=[{"publication-number": "1-2024", "notice-subtype": "unknown"}],
            ),
            page=1,
            coverage=c,
        )
    assert c["periods"]["2024"]["failed"] == 1


def test_parse_failure_moves_pending_and_cannot_be_counted_twice():
    from railway_engine.acquisition.projects.notices import notice_finished

    c = {}
    search_page(
        dict(
            totalNoticeCount=1,
            notices=[{"publication-number": "1-2024", "notice-subtype": "29"}],
        ),
        page=1,
        coverage=c,
    )
    notice_finished(c, "1-2024", "failed")
    notice_finished(c, "1-2024", "failed")
    assert c["periods"]["2024"]["pending"] == 0 and c["periods"]["2024"]["failed"] == 1


def test_adapter_retains_search_hashes_and_marks_legacy_partial():
    from io import BytesIO
    from types import SimpleNamespace
    import json
    from railway_engine.acquisition.projects.adapter import NoticeAdapter

    page = {"totalNoticeCount": 1, "notices": [{"publication-number": "1-2023"}]}

    class Store:
        def open(self, *args):
            return BytesIO(json.dumps(page).encode())

    class HTTP:
        def fetch(self, *args, **kwargs):
            return {"artifact_sha": "a" * 64}

    adapter = NoticeAdapter("source")
    assert (
        list(
            adapter.discover(
                SimpleNamespace(http=HTTP(), store=Store(), actor_context={}),
                dict(
                    max_pages=1,
                    page_size=250,
                    endpoint="https://example.invalid",
                    query="synthetic",
                ),
                None,
            )
        )
        == []
    )
    assert adapter.coverage["status"] == "partial"
    assert adapter.coverage["search_artifact_shas"] == ["a" * 64]


def test_job_record_count_does_not_include_coverage_counters():
    from railway_engine.acquisition.projects.handlers import result

    report = result(
        "a" * 64,
        1,
        counters={
            "source_rows": 1,
            "fact.money_flow": 2,
            "ted_2023_parsed": 1,
            "ted_2023_eligible": 1,
        },
    )
    assert report["record_count"] == 2


@pytest.mark.parametrize(
    "malformed,capped", [(False, False), (False, True), (True, False)]
)
def test_discovery_pending_capped_and_failed_are_never_complete(malformed, capped):
    from io import BytesIO
    from types import SimpleNamespace
    import json
    from railway_engine.acquisition.projects.adapter import NoticeAdapter
    from railway_engine.acquisition.projects.notices import notice_finished

    page = dict(
        totalNoticeCount=2 if capped else 1,
        notices=[{"publication-number": "1-2023", "notice-subtype": "29"}],
    )

    class Store:
        def open(self, *args):
            return BytesIO(b"invalid JSON" if malformed else json.dumps(page).encode())

    class HTTP:
        def fetch(self, *args, **kwargs):
            return {"artifact_sha": "b" * 64}

    adapter = NoticeAdapter("source")

    def discover():
        return list(
            adapter.discover(
                SimpleNamespace(http=HTTP(), store=Store(), actor_context={}),
                dict(
                    max_pages=1,
                    page_size=1,
                    endpoint="https://example.invalid",
                    query="synthetic",
                ),
                None,
            )
        )

    if malformed:
        with pytest.raises(ValueError):
            discover()
        assert adapter.coverage["status"] == "failed"
    else:
        assert len(discover()) == 1
        assert adapter.coverage["status"] == ("capped" if capped else "pending")
        notice_finished(adapter.coverage, "1-2023", "parsed")
        assert adapter.coverage["status"] == ("capped" if capped else "complete")
    assert adapter.coverage["search_artifact_shas"] == ["b" * 64]
