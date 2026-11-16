import json
from uuid import UUID
import pytest

BODY = dict(schema_version="rail-refresh/1", workspace_id=str(UUID(int=1)),
            source_id="7bf19d3e-f3f8-5e73-95a3-ae14cba2c5a1", flow_key="stats_refresh",
            job_key=f"{UUID(int=1)}:eurostat:1", config_revision="1", timezone="Europe/Brussels",
            local_times=["11:30", "23:30"], catch_up="latest", freshness_s=86400)


@pytest.mark.parametrize("change", [dict(extra=True), dict(workspace_id=str(UUID(int=2))),
    dict(catch_up="all"), dict(local_times=["02:30"]), dict(timezone="Europe/Luxembourg"),
    dict(freshness_s=True), dict(config_revision=""), dict(source_id="not-uuid")])
def test_closed_config_rejects_unsafe_input(change):
    from railway_engine.refresh.config import RefreshConfig
    with pytest.raises(ValueError):
        RefreshConfig.from_dict(BODY | change)


def test_bounded_config_reads(tmp_path):
    from railway_engine.refresh.config import load
    path = tmp_path / "config.json"
    path.write_text(json.dumps(BODY))
    assert load(path).body() == BODY
    path.write_bytes(b" " * 32769)
    with pytest.raises(ValueError, match="32 KiB"):
        load(path)
