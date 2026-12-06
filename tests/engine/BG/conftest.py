import sys
from pathlib import Path
import psycopg
import pytest
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from infra.containers.test_support import migrated_test_database


@pytest.fixture
def database_url():
    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        yield url


@pytest.fixture
def db(database_url):
    with psycopg.connect(database_url, autocommit=True, row_factory=dict_row) as conn:
        yield conn


@pytest.fixture
def setup(db):
    from .support import setup_jobs

    return setup_jobs(db)


@pytest.fixture
def chain(db, monkeypatch):
    from uuid import uuid4
    import os
    import shutil
    from .support import Chain

    marker = Path(
        os.environ.get("RAIL_EXTERNAL_DRIVE_MARKER", "~/railway-data/README.md")
    ).expanduser()
    assert marker.is_file(), "T9 marker required"
    base = Path(
        os.environ.get("RAIL_RAW_ROOT", "~/railway-data/b-grouping/raw")
    ).expanduser()
    raw = base / ("test-" + uuid4().hex)
    raw.mkdir(parents=True)
    monkeypatch.setenv("RAIL_RAW_ROOT", str(raw))
    monkeypatch.setenv("RAIL_EXTERNAL_DRIVE_MARKER", str(marker))
    try:
        yield Chain(
            db,
            raw,
            marker,
            spec=__import__(
                "railway_engine.acquisition.stats.service", fromlist=["source_specs"]
            ).source_specs()[0]
            | {"datasets": ["rail_pa_total"]},
        )
    finally:
        shutil.rmtree(raw)
