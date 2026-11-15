"""J manifests expand C-owned schema references at registration time."""

import json
from pathlib import Path

from railway_engine.jobs import Jobs

from .contracts import ROOT


def manifests():
    config = json.loads(Path(__file__).with_name("processors.json").read_text())
    for m in config:
        for field in ("payload_schema", "result_schema"):
            m[field] = json.loads((ROOT / "contracts" / m[field]).read_text())
    return config


def install(connection):
    jobs = Jobs(connection.info.dsn)
    for manifest in manifests():
        jobs.register(manifest)
