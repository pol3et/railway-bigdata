"""U6/U7: only present evidence produces blank drafts; shortfall is explicit."""
from railway_engine.evaluation.checkpoint.corpus import build_drafts, empty_state
from railway_engine.review import digest

def test_real_selection_never_padded():
    corpus = dict(schema_version="railway-eval-corpus-v1",source_asof="2026-11-16T00:00:00Z",
        system_asof="2026-11-16T00:00:00Z", entries=[],catalogue_ids=[],decision_ids=[])
    selection = [dict(case_id="missing",category="statistics_lookup",record_ids=["missing"],
        question="What is missing?",language="en",set_role="sealed_final",evidence_family="test")]
    cases, shortages = build_drafts(corpus, empty_state(), selection)
    assert cases == [] and shortages["statistics_lookup"] == 8

def test_selected_rows_are_blank_and_pinned():
    uid="00000000-0000-4000-8000-000000000001"
    corpus = dict(schema_version="railway-eval-corpus-v1",source_asof="2026-11-16T00:00:00Z",
        system_asof="2026-11-16T00:00:00Z",catalogue_ids=[],decision_ids=[],entries=[dict(record_id=uid,
        passage_id=None, reading_id=uid,evidence_id=uid,artifact_sha256="a"*64,locator="/value",
        content='{"value":"12"}',strength="native_verified",critical_flags=[],group_id="series:one")])
    selection = [dict(case_id="one",category="statistics_lookup",record_ids=[uid],
        question="What is the stored value?",language="en",set_role="sealed_final",evidence_family="test")]
    cases, shortages = build_drafts(corpus, empty_state(), selection)
    assert len(cases)==1 and cases[0]["targets"] is None and cases[0]["answerable"] is None
    assert cases[0]["corpus_sha256"] == digest(corpus)
    assert cases[0]["group_id"] == "series:one"
    assert shortages["statistics_lookup"] == 7
