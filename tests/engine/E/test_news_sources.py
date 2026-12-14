"""Source registration respects reviewed configuration, never URL heuristics."""

from contextlib import nullcontext
from types import SimpleNamespace

import yaml


def test_press_sources_register_as_news_without_rewriting_existing_metadata(monkeypatch):
    from railway_engine.jobs import bootstrap
    from railway_engine.acquisition.stats import service

    statements = []

    class Database:
        def transaction(self):
            return nullcontext()

        def execute(self, statement, parameters=()):
            statements.append((statement, parameters))

    monkeypatch.setattr(service, "prepare_sources", lambda db: None)
    bootstrap.seed_sources(SimpleNamespace(connection=lambda: nullcontext(Database())))
    seeds = yaml.safe_load((bootstrap.ROOT / "config/sources/documents.yaml").read_text())["documents"]
    inserts = {params[1]: (sql, params) for sql, params in statements
               if "INSERT INTO raw.source(id," in sql}
    for seed in sorted(seeds, key=lambda item: item["kind"] != "press"):
        sql, params = inserts["document:" + seed["id"]]
        expected = "news" if seed["kind"] == "press" else "document"
        assert seed.get("source_kind", "document") == expected
        assert params[3] == expected
        assert "ON CONFLICT DO NOTHING" in sql
