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
from conftest import PREFIX, ROOT
from psycopg import sql
from psycopg.conninfo import make_conninfo

from railway_engine.storage import Storage


def main():
    marker = Path("<data-drive>/README.md").expanduser()
    if not marker.is_file():
        raise SystemExit("Required external drive marker is missing")
    root = marker.parent / "<user>/data/RAILWAY/eng-r" / ("acceptance-" + uuid4().hex)
    root.mkdir(parents=True)
    options = {"host": "127.0.0.1", "port": 55422, "user": "postgres"}
    name = "r_acceptance_" + uuid4().hex
    try:
        with psycopg.connect(dbname="postgres", autocommit=True, **options) as admin:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            try:
                dsn = make_conninfo(dbname=name, **options)
                with psycopg.connect(dsn, autocommit=True) as db:
                    for migration in PREFIX:
                        db.execute((ROOT / "db/migrations" / migration).read_text())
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
                admin.execute(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                        sql.Identifier(name)
                    )
                )
    finally:
        shutil.rmtree(root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
