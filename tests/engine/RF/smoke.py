"""One controlled scheduled window; never a live timer or a publisher request."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from tests.engine.BG.support import Chain
from tests.engine.RF.support import FIXTURES, blocked_sockets, fixture_inputs
from infra.containers.test_support import migrated_test_database


def dump(output, name, value):
    (output / name).write_text(json.dumps(value, indent=2, default=str) + "\n")


def journey(chain, config, timer, db):
    from railway_engine.acquisition.gateway import handlers
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.refresh.status import status

    due = datetime.fromisoformat("2026-11-17T10:30:00Z")
    launches = timer.tick(due)
    root = launches[0]["root_run_id"]
    claim = chain.jobs.claim("RF-discover", lanes=["net"], queue_keys=["net"])
    handlers.discover(HandlerContext(chain.jobs, claim), claim.run["payload"])
    inputs = {d: fixture_inputs(d) for d in chain.spec["datasets"]}
    fetched = {}
    for dataset, bodies in inputs.items():
        fetched[dataset] = chain.fetch(dataset + ":data", bodies["data"])["fetch_id"]
        chain.fetch(dataset + ":structure", bodies["structure"])
    checks = {"data_before_toc_waits": db.execute(
        "SELECT count(*) AS n FROM ops.run WHERE processor_key='acq.stats_parse@1'").fetchone()["n"] == 0}
    chain.fetch("eurostat:toc", b"<root>" + b"".join(b["toc"] for b in inputs.values()) + b"</root>")
    payloads = [row["payload"] for row in db.execute("SELECT payload FROM ops.run WHERE processor_key='acq.stats_parse@1'")]
    checks["exact_capture_and_manifest_handoff"] = len(payloads) == 3 and all(
        p["fetch_id"] == fetched[p["parser_id"]] and len(p["input_manifest_sha"]) == 64 for p in payloads)
    chain.settle()
    checks["root_succeeded"] = db.execute("SELECT status FROM ops.run WHERE id=%s", (root,)).fetchone()["status"] == "succeeded"
    checks["three_pinned_readings"] = db.execute("SELECT count(*) AS n FROM core.reading WHERE status='published' AND input_manifest_sha IS NOT NULL").fetchone()["n"] == 3
    checks["repeat_tick_deduplicates"] = timer.tick(due) == []
    report = status(chain.admin_jobs, config)
    checks["publication_freshness"] = report["state"] == "fresh"
    return {"origin": "recorded fixture replay; synthetic metadata and freight; no live HTTP",
            "live_windows_proven": 0, "review_dependent_corpus_cap": 0,
            "checks": checks, "launches": launches, "parse_payloads": payloads, "status": report}


def main(argv=None):
    import psycopg
    from psycopg.conninfo import make_conninfo
    from psycopg.rows import dict_row
    from railway_engine.acquisition.stats.service import source_specs
    from railway_engine.jobs import Jobs
    from railway_engine.refresh.config import RefreshConfig
    from railway_engine.refresh.setup import install
    from railway_engine.refresh.timer import Timer

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["controlled"])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    marker = Path("~/railway-data/README.md").expanduser()
    if not marker.is_file():
        raise RuntimeError("T9 marker required")
    raw = Path("~/railway-data/b-refresh").expanduser() / ("smoke-" + uuid4().hex)
    raw.mkdir(parents=True)
    try:
        with blocked_sockets(), patch.dict(os.environ, {"RAIL_RAW_ROOT": str(raw), "RAIL_EXTERNAL_DRIVE_MARKER": str(marker)}):
            with migrated_test_database(None, "postgresql://postgres@127.0.0.1:55430/postgres") as url:
                with psycopg.connect(url, autocommit=True, row_factory=dict_row) as db:
                    chain = Chain(db, raw, marker, source_specs()[0])
                    config = RefreshConfig.from_dict(dict(schema_version="rail-refresh/1",
                        workspace_id=str(chain.context.workspace_id), source_id=chain.source, flow_key="stats_refresh",
                        job_key=f"{chain.context.workspace_id}:eurostat:1", config_revision="1",
                        timezone="Europe/Brussels", local_times=["11:30", "23:30"], catch_up="latest", freshness_s=86400))
                    install(chain.admin_jobs, config, now=datetime.fromisoformat("2026-11-17T10:00:00Z"))
                    timer = Timer(Jobs(make_conninfo(url, options="-c role=job_runner")), config)
                    result = journey(chain, config, timer, db)
                    dump(output, "controlled-window.json", result)
                    for name, query in {
                        "captures.json": "SELECT id,source_id,run_id,request_key,outcome,artifact_sha,captured_at FROM raw.fetch ORDER BY captured_at,id",
                        "groups.json": "SELECT * FROM admin.v_stats_input_groups ORDER BY created_at,id",
                        "manifests.json": "SELECT sha256,kind,body FROM raw.manifest ORDER BY sha256",
                        "readings.json": "SELECT id,edition_id,status,published_at,input_manifest_sha FROM core.reading ORDER BY published_at,id",
                    }.items():
                        dump(output, name, db.execute(query).fetchall())
                    (output / "events.jsonl").write_text("".join(json.dumps(e, default=str) + "\n" for e in db.execute("SELECT * FROM ops.run_event ORDER BY seq")))
        code = 0 if all(result["checks"].values()) else 1
        dump(output, "execution.json", {"head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "working_tree_diff": subprocess.check_output(["git", "diff", "--stat"], cwd=ROOT, text=True),
            "command": sys.argv, "exit_code": code, "network": "Python sockets blocked; local libpq database only",
            "fixtures": json.loads((FIXTURES / "responses.json").read_text())})
        print(json.dumps({"checks": result["checks"], "exit_code": code}))
        return code
    finally:
        shutil.rmtree(raw)


if __name__ == "__main__":
    raise SystemExit(main())
