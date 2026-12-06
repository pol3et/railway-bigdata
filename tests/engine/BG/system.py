"""Queued fixture replay through the production parser and scoped worker role."""

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
if __package__:
    from .support import Chain, fixture_inputs, visible, freeze, crash_and_recover
else:
    from support import Chain, fixture_inputs, visible, freeze, crash_and_recover


def journey(chain, db):
    from psycopg.types.json import Jsonb
    from railway_engine.jobs.runner import LeaseLost

    checks, visibility = {}, []
    inputs = fixture_inputs()
    chain.start("system-A")
    chain.fetch("rail_pa_total:data", inputs["data"])
    checks["data_first_hidden"] = visible(db) == []
    chain.finish(inputs, order=("toc", "structure"))
    first = visible(db)
    checks["golden_cells"] = [int(r["value_num"]) for r in first] == [10263, 7710]
    original = chain.group()["input_manifest_sha"]
    chain.start("system-AA")
    chain.finish(inputs)
    checks["unchanged_manifest"] = chain.group()["input_manifest_sha"] == original
    checks["unchanged_reading"] = visible(db)[0]["reading_id"] == first[0]["reading_id"]
    chain.start("system-synthetic-B")
    chain.finish(fixture_inputs(revision=True))
    checks["synthetic_revision"] = visible(db)[0]["value_num"] == 10264
    chain.start("system-return-A")
    data = chain.fetch("rail_pa_total:data", inputs["data"])
    pending = visible(db)
    checks["return_pending_keeps_B"] = pending[0]["value_num"] == 10264
    context, sha, body = freeze(db)
    visibility.append({"phase": "pending_return_A", "rows": pending, "frozen_sha": sha})
    chain.finish(inputs, order=("toc", "structure"))
    current = visible(db)
    checks["return_uses_exact_capture"] = (
        current[0]["value_num"] == 10263
        and str(current[0]["fetch_id"]) == data["fetch_id"]
    )
    values = db.execute(
        "SELECT agent_v.manifest_rows(%s,%s,'records',%s) AS rows",
        (Jsonb(context), sha, [v["id"] for v in pending]),
    ).fetchone()["rows"]
    checks["frozen_task_unchanged"] = sorted(
        v["data"]["value_num"] for v in values
    ) == ["10264", "7710"]
    visibility.append({"phase": "completed_return_A", "rows": current})
    crash = crash_and_recover(chain, db, inputs)
    checks["crash_rolls_back_then_recovers"] = crash["recovered"]
    chain.start("system-cancelled")
    chain.fetch("rail_pa_total:data", inputs["data"])
    chain.fetch("eurostat:toc", inputs["toc"])

    def cancel(claim):
        chain.admin_jobs.cancel(chain.root, context=chain.context)

    try:
        chain.fetch("rail_pa_total:structure", inputs["structure"], before=cancel)
    except LeaseLost:
        checks["cancel_prevents_seal"] = chain.group()["sealed_at"] is None
    else:
        checks["cancel_prevents_seal"] = False
    return {
        "checks": checks,
        "visibility": visibility,
        "crash": crash,
        "limitations": [],
        "kind": "fixture replay; synthetic metadata and B revision; no live publisher or model calls",
    }


def dump(output, name, value):
    (output / name).write_text(json.dumps(value, indent=2, default=str) + "\n")


def main():
    import psycopg
    from psycopg.rows import dict_row
    from infra.containers.test_support import migrated_test_database
    from railway_engine.acquisition.stats.service import source_specs

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    marker = Path(
        os.environ.get("RAIL_EXTERNAL_DRIVE_MARKER", "~/railway-data/README.md")
    ).expanduser()
    if not marker.is_file():
        raise RuntimeError("T9 marker required")
    base = Path(
        os.environ.get("RAIL_RAW_ROOT", "~/railway-data/b-grouping/raw")
    ).expanduser()
    raw = base / ("system-" + uuid4().hex)
    raw.mkdir(parents=True)
    previous = os.environ.get("RAIL_RAW_ROOT")
    os.environ["RAIL_RAW_ROOT"] = str(raw)
    exit_code = 1
    try:
        with migrated_test_database(
            None, "postgresql://postgres@127.0.0.1:55430/postgres"
        ) as url:
            with psycopg.connect(url, autocommit=True, row_factory=dict_row) as db:
                chain = Chain(
                    db, raw, marker, source_specs()[0] | {"datasets": ["rail_pa_total"]}
                )
                try:
                    result = journey(chain, db)
                    dump(output, "checks.json", result)
                    dump(output, "visibility.json", result["visibility"])
                    exit_code = 0 if all(result["checks"].values()) else 1
                    print(json.dumps(result, default=str))
                finally:
                    for name, query in {
                        "captures.json": "SELECT id,source_id,run_id,request_key,outcome,artifact_sha,captured_at FROM raw.fetch ORDER BY captured_at,id",
                        "groups.json": "SELECT * FROM admin.v_stats_input_groups ORDER BY created_at,id",
                        "manifests.json": "SELECT sha256,kind,body FROM raw.manifest ORDER BY sha256",
                        "readings.json": "SELECT id,edition_id,status,published_at,input_manifest_sha FROM core.reading ORDER BY published_at,id",
                    }.items():
                        dump(output, name, db.execute(query).fetchall())
                    events = db.execute(
                        "SELECT * FROM ops.run_event ORDER BY seq"
                    ).fetchall()
                    (output / "events.jsonl").write_text(
                        "".join(json.dumps(e, default=str) + "\n" for e in events)
                    )
    finally:
        shutil.rmtree(raw)
        if previous is None:
            os.environ.pop("RAIL_RAW_ROOT", None)
        else:
            os.environ["RAIL_RAW_ROOT"] = previous
        dump(
            output,
            "execution.json",
            {
                "head": os.environ.get("BG_HEAD", "unrecorded"),
                "command": sys.argv,
                "exit_code": exit_code,
                "parser": "railway_engine.acquisition.stats.jobs.stats_parse",
            },
        )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
