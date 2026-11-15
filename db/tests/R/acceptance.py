"""Disposable, real-database CLI dry run on the required external drive."""

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import psycopg
from conftest import OWNERS, ROOT
from infra.containers.test_support import migrated_test_database

from railway_engine.storage import Storage


def main():
    marker = Path("<data-drive>/README.md").expanduser()
    if not marker.is_file():
        raise SystemExit("Required external drive marker is missing")
    root = marker.parent / "<user>/data/RAILWAY/eng-int" / ("acceptance-" + uuid4().hex)
    root.mkdir(parents=True)
    try:
        with migrated_test_database(OWNERS, "postgresql://postgres@127.0.0.1:55422/postgres") as dsn:
            with psycopg.connect(dsn, autocommit=True) as db:
                source = str(
                    db.execute(
                        "SELECT id FROM raw.source WHERE source_key='system-storage'"
                    ).fetchone()[0]
                )
                workspace = str(
                    db.execute(
                        "SELECT id FROM app.workspace WHERE slug='system'"
                    ).fetchone()[0]
                )
                store = Storage(root, db)
                artifact = store.put(
                    io.BytesIO(b"Synthetic R CLI acceptance; not course evidence."),
                    {
                        "source_id": source,
                        "artifact_class": "page_image",
                        "durability": "regenerable",
                        "retention_class": "regenerable",
                        "run_id": None,
                        "media_type": "text/plain",
                    },
                )
                env = dict(
                    os.environ,
                    RAIL_RAW_ROOT=str(root),
                    RAIL_DATABASE_URL=dsn,
                    RAIL_WORKSPACE_ID=workspace,
                    PYTHONPATH=str(ROOT / "src"),
                )
                central = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "railway_engine",
                        "storage",
                        "cleanup",
                        "--class",
                        "regenerable",
                        "--dry-run",
                    ],
                    env=env,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                print("Central dispatcher exit:", central.returncode)
                assert central.returncode == 0, central.stderr
                if central.returncode:
                    print(central.stderr.strip())
                command = [
                    sys.executable,
                    "-m",
                    "railway_engine.storage",
                    "cleanup",
                    "--class",
                    "regenerable",
                    "--dry-run",
                ]
                result = subprocess.run(
                    command, env=env, text=True, capture_output=True, check=False
                )
                print("Component CLI:", result.stdout.strip())
                if result.returncode:
                    print(result.stderr)
                    return result.returncode
                inventory = json.loads(result.stdout)
                assert inventory == {
                    "eligible": [artifact["sha256"]],
                    "protected": [],
                    "removed": [],
                    "failures": [],
                }
                assert (
                    (root / artifact["storage_key"]).read_bytes()
                    == b"Synthetic R CLI acceptance; not course evidence."
                )
                print(
                    "PASS: inventory only; registered bytes unchanged; no cited deletion"
                )
    finally:
        shutil.rmtree(root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
