"""Real E/D/R publication and Q normalization; the input PDF is synthetic."""

# ruff: noqa: F811 -- imported pytest fixtures are resolved by parameter name

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "local_model: loads or validates the pinned local embedding assets")


def pytest_collection_modifyitems(items):
    # This labels resource use; canonical scope F still runs every test unless
    # the lightweight launcher explicitly requests `-m 'not local_model'`.
    for item in items:
        if "real_embedder" in item.fixturenames:
            item.add_marker(pytest.mark.local_model)

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from tests.engine.E.conftest import (  # noqa: F401
    db,
    handoff,
    hints,
    parser,
    pdf_bytes,
    policy,
    publication,
)


@pytest.fixture
def database():
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        None,
        "postgresql://postgres@127.0.0.1:55455/postgres",
    ) as dsn:
        yield dsn


@pytest.fixture
def raw_root(monkeypatch):
    assert (Path.home() / "t9/README.md").is_file()
    parent = Path.home() / "t9/<user>/data/RAILWAY/eng-f/tests"
    parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=parent, prefix="synthetic-") as path:
        monkeypatch.setenv("RAIL_RAW_ROOT", path)
        yield Path(path)


@pytest.fixture
def published(publication, db):
    from railway_engine.documents.tables import normalize_tables

    publisher, draft, images, _, context, _storage = publication
    assert draft["blocks"], "E synthetic fixture must contain parsed text"
    tables = normalize_tables(
        draft,
        {
            "publisher_family": "unknown",
            "locale": "en",
            "symbol_policy_version": "1",
        },
    )
    result = publisher.publish_document(draft, images, tables, context)
    db.commit()
    return result, draft, context


class FixedEmbedder:
    """Deliberately synthetic vectors for algebra/revision tests, never recall evidence."""

    model = "BAAI/bge-m3"
    revision = "5617a9f61b028005a4858fdac845db406aefb181"
    dimension = 1024

    def encode(self, texts):
        return [[1.0] + [0.0] * 1023 for text in texts]


@pytest.fixture
def embedder():
    return FixedEmbedder()


@pytest.fixture(scope="session")
def real_embedder():
    from railway_engine.documents.search.embeddings import LocalEmbedder

    return LocalEmbedder(
        os.environ.get(
            "RAIL_MODEL_CACHE_ROOT", "<data-drive>/models/hf/railway-17nov"
        )
    )


@pytest.fixture
def config(embedder):
    return {
        "embedding_model": embedder.model,
        "model_revision": embedder.revision,
        "keyword_engine": "builtin",
    }


@pytest.fixture
def indexed(published, db, embedder, config):
    from railway_engine.documents.search import SearchService

    service = SearchService(db, embedder=embedder)
    reading = published[0]["parse_run_id"]
    result = service.index_reading(reading, config)
    db.commit()
    return service, reading, result
