import os
import shutil
import sys
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from infra.containers.test_support import migrated_test_database


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    from .support import blocked_sockets
    with blocked_sockets():
        yield


@pytest.fixture
def db():
    with migrated_test_database(None, "postgresql://postgres@127.0.0.1:55430/postgres") as url:
        with psycopg.connect(url, autocommit=True, row_factory=dict_row) as connection:
            yield connection


@pytest.fixture
def chain(db, monkeypatch):
    from tests.engine.BG.support import Chain
    from railway_engine.acquisition.stats.service import source_specs

    marker = Path("~/railway-data/README.md").expanduser()
    assert marker.is_file(), "T9 marker required"
    raw = Path("~/railway-data/b-refresh").expanduser() / ("test-" + uuid4().hex)
    raw.mkdir(parents=True)
    monkeypatch.setenv("RAIL_RAW_ROOT", str(raw))
    monkeypatch.setenv("RAIL_EXTERNAL_DRIVE_MARKER", str(marker))
    try:
        yield Chain(db, raw, marker, source_specs()[0])
    finally:
        shutil.rmtree(raw)


@pytest.fixture
def config(chain):
    from railway_engine.refresh.config import RefreshConfig

    return RefreshConfig.from_dict(dict(
        schema_version="rail-refresh/1", workspace_id=str(chain.context.workspace_id),
        source_id=chain.source, flow_key="stats_refresh",
        job_key=f"{chain.context.workspace_id}:eurostat:1", config_revision="1",
        timezone="Europe/Brussels", local_times=["11:30", "23:30"],
        catch_up="latest", freshness_s=86400,
    ))
