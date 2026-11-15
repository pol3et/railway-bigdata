from railway_engine.acquisition.projects import capture
from railway_engine.acquisition.projects.seeds import load


def test_seed_capture_reports_unavailable_and_preserves_handoff():
    class Gateway:
        def __init__(self):
            self.calls = []

        def fetch(self, ref, **kwargs):
            self.calls.append(ref)
            return {"kind": "gone", "http_status": 404}

    gateway = Gateway()
    documents = load("config/sources/documents.yaml")
    results = capture.fetch_documents(
        gateway,
        documents,
        source_for=lambda item: "10000000-0000-4000-8000-000000000001",
    )
    assert len(results) == 10
    assert all(r["status"] == "unavailable" for r in results)
    assert all("handoff" not in r for r in results)


def test_discovery_returns_only_contract_itemrefs():
    from railway_engine.acquisition.projects.adapter import PortfolioAdapter
    from railway_engine.acquisition.projects.contracts import validate

    adapter = PortfolioAdapter("10000000-0000-4000-8000-000000000001")
    refs = list(adapter.discover(None, None, None))
    assert len(refs) == 3
    for ref in refs:
        validate("schema/acquisition.schema.json", ref)
