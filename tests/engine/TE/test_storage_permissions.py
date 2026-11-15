from io import BytesIO
import importlib.util
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb


def test_agent_storage_is_limited_to_system_model_artifacts(db, tmp_path):
    assert importlib.util.find_spec("railway_engine.runtime.loop"), "Live runtime storage adapter missing"
    from railway_engine.runtime.loop.host import ModelStorage
    root=tmp_path/"models"; root.mkdir()
    marker=tmp_path/"README.md"
    source=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
    db.execute("SET ROLE rail_agent_writer")
    store=ModelStorage(root,db,mount_marker=marker)
    try:
        artifact=store.put(BytesIO(b"synthetic model response"), dict(source_id=source,artifact_class="model_response",
            durability="unique_derived",retention_class="unique_derived",media_type="application/json",run_id=None))
        assert artifact["artifact_class"]=="model_response"
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("SELECT * FROM raw.artifact")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            store.put(BytesIO(b"forged publisher bytes"), dict(source_id=source,artifact_class="publisher_response",
                durability="original",retention_class="original",media_type="text/plain",run_id=None))
    finally:
        db.execute("RESET ROLE")
