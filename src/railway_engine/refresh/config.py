"""Closed local configuration and pins obtained from acquisition's public APIs."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
from uuid import UUID

from railway_engine.data_root import default_marker
from .schedule import LOCAL_TIMES, TIMEZONE

MAX_CONFIG_BYTES = 32768


class RefreshPaused(RuntimeError):
    """A durable pause requires an explicit, verified resume."""


@dataclass(frozen=True)
class RefreshConfig:
    schema_version: str
    workspace_id: str
    source_id: str
    flow_key: str
    job_key: str
    config_revision: str
    timezone: str
    local_times: tuple[str, str]
    catch_up: str
    freshness_s: int

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or set(value) != set(cls.__dataclass_fields__):
            raise ValueError("Refresh config requires exactly the documented fields")
        value = dict(value)
        for key in ("workspace_id", "source_id"):
            value[key] = str(UUID(value[key]))
        if (value["schema_version"] != "rail-refresh/1" or value["flow_key"] != "stats_refresh"
                or value["catch_up"] != "latest" or value["timezone"] != TIMEZONE
                or value["local_times"] != list(LOCAL_TIMES)
                or type(value["freshness_s"]) is not int or value["freshness_s"] != 86400
                or not isinstance(value["config_revision"], str)
                or not re.fullmatch(r"[1-9][0-9]{0,5}", value["config_revision"])
                or value["job_key"] != f'{value["workspace_id"]}:eurostat:{value["config_revision"]}'):
            raise ValueError("Unsupported refresh definition or workspace job identity")
        value["local_times"] = tuple(value["local_times"])
        return cls(**value)

    def body(self):
        return asdict(self) | {"local_times": list(self.local_times)}


def load(path):
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError("Refresh config exceeds 32 KiB")
    return RefreshConfig.from_dict(json.loads(raw))


def require_storage():
    marker = Path(os.environ.get("RAIL_EXTERNAL_DRIVE_MARKER") or default_marker()).expanduser()
    if not marker.is_file():
        raise RuntimeError("T9 marker required for refresh")


def recipe_snapshot(config):
    from railway_engine.acquisition.stats.service import source_specs
    from railway_engine.acquisition.stats.grouping import StatisticsGrouping
    from railway_engine.acquisition.stats.parser import VERSION, configuration_digest

    matches = [s for s in source_specs() if str(s["source_id"]) == config.source_id]
    if len(matches) != 1 or matches[0]["source_key"] != "eurostat-statistics":
        raise ValueError("Refresh requires one registered Eurostat source")
    spec = matches[0]
    group = StatisticsGrouping(spec, config.source_id)
    return {"group_spec_digest": group.spec_digest, "parser_version": VERSION,
            "datasets": {d: configuration_digest(d) for d in sorted(spec["datasets"])}}


def definition_matches(row, config, recipe):
    return (row["definition"] == config.body() and row["recipe"] == recipe
            and str(row["workspace_id"]) == config.workspace_id
            and row["job_key"] == config.job_key and row["flow_key"] == config.flow_key
            and row["processor_key"] == "acq.discover@1"
            and row["params"] == {"source_id": config.source_id}
            and row["schedule"] == "daily:11:30,23:30" and row["timezone"] == TIMEZONE
            and row["job_enabled"] and row["flow_enabled"])


SELECT_SCHEDULE = """SELECT s.*,j.job_key,j.params,j.schedule,j.timezone,j.processor_key,
 j.last_planned_window,j.next_due_at,j.enabled AS job_enabled,f.flow_key,f.enabled AS flow_enabled
 FROM ops.refresh_schedule s JOIN ops.job j ON j.id=s.job_id JOIN ops.flow f ON f.id=j.flow_id
 WHERE j.job_key=%s AND f.flow_key=%s"""
