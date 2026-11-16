"""TF adapter regressions; real SQL authorization is exercised in db/tests/TF."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from psycopg.pq import TransactionStatus

from railway_engine.calculations import CalculationError
from railway_engine.documents.search.service import SearchService
from railway_engine.tools.evidence import snapshot
from railway_engine.tools.workspace.service import WorkspaceTools


def test_U12_U13_snapshot_requires_idle_connection():
    db = SimpleNamespace(info=SimpleNamespace(transaction_status=TransactionStatus.INTRANS))
    with pytest.raises(CalculationError, match="idle"):
        snapshot.freeze(db, {}, expires_at="2099-01-01T00:00:00Z")


def test_U10_workspace_has_trusted_manifest_metadata():
    service = WorkspaceTools(None)
    assert hasattr(service, "manifest_handle"), "MCP transport only propagates existing attributes"


def test_U9_task_reader_uses_only_manifest_sql():
    calls = []
    class DB:
        def execute(self, query, params):
            calls.append((query, params))
            assert "agent_v.manifest_rows" in query
            return SimpleNamespace(fetchone=lambda: ([],))
    service = SearchService.for_task(DB(), {"task_id": "t"}, "a" * 64, embedder=None)
    assert service._passages(["00000000-0000-0000-0000-000000000001"]) == []
    assert len(calls) == 1
    assert calls[0][1][1] == "a" * 64


def test_U9_no_unscoped_task_fallback():
    with pytest.raises((ValueError, CalculationError)):
        SearchService.for_task(None, {}, None, embedder=None)


def test_U27_search_provider_failure_stays_frozen():
    calls = []
    class Embedder:
        model, revision = "local", "pinned"
        def encode(self, texts): raise RuntimeError("synthetic provider failure")
    class DB:
        def execute(self, query, params):
            calls.append((query, params))
            assert "agent_v.manifest_search" in query
            return SimpleNamespace(fetchone=lambda: ({"keyword": [], "vector": [], "merged": [],
                "failures": ["QUERY_EMBEDDING_UNAVAILABLE"], "documents_considered": 0, "keyword_engine": "builtin"},))
    service = SearchService.for_task(DB(), {"task_id": "t"}, "a" * 64, embedder=Embedder())
    assert service.search_passages("test")["hits"] == []
    assert calls[0][1][-1] is None
