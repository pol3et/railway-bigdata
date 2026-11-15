"""Run the real component CLI twice under migrator; destroy only our database/files."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.conninfo import make_conninfo

from infra.containers.test_support import migrated_test_database


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--handoff", type=Path)
    parser.add_argument("--handoff-sha256")
    args = parser.parse_args()
    marker = Path("<data-drive>/README.md").expanduser()
    if not marker.is_file():
        raise RuntimeError("T9 required")
    root = marker.parent / "<user>/data/RAILWAY/eng-i" / ("cli-" + uuid4().hex)
    root.mkdir(parents=True)
    try:
        with migrated_test_database(
            {"DA", "DB", "DC", "T", "S", "R", "G", "J", "H", "I"},
            "postgresql://postgres@127.0.0.1:55449/postgres",
        ) as url:
            env = dict(
                os.environ,
                RAIL_RAW_ROOT=str(root),
                RAIL_MIGRATOR_DATABASE_URL=make_conninfo(url, user="migrator"),
            )
            command = [
                sys.executable,
                "-m",
                "railway_engine",
                "seed_import",
                "import",
                "--manifest",
                str(args.manifest),
                "--out",
                str(args.out),
            ]
            if args.handoff:
                command += [
                    "--handoff",
                    str(args.handoff),
                    "--handoff-sha256",
                    args.handoff_sha256,
                ]
            for attempt in range(2):
                subprocess.run(command, env=env, check=True)
                receipt_sha = hashlib.sha256(args.out.read_bytes()).hexdigest()
                if attempt == 0:
                    first_sha = receipt_sha
                else:
                    assert receipt_sha == first_sha
            with psycopg.connect(url) as db:
                result = db.execute("""SELECT (SELECT count(*) FROM stats.observation),(SELECT count(*) FROM fact.money_flow),
                    (SELECT count(*) FROM entity.entity_identifier WHERE scheme='legacy_seed'),
                    (SELECT count(*) FROM review.decision),(SELECT count(*) FROM ops.admin_action WHERE action='seed.import'),
                    (SELECT count(*) FROM raw.artifact)""").fetchone()
                assert result[:5] == (585, 2, 404, 0, 1)
                assert result[5] == (8 if args.handoff else 7)
                print(
                    "CLI import and rerun: observations=585 money=2 identifiers=404 decisions=0 receipts=1 artifacts="
                    + str(result[5])
                )
                print("Identical accounting SHA-256: " + first_sha)
                print("PostgreSQL: " + db.execute("SHOW server_version").fetchone()[0])
                # The proposed short alias belongs to P's loader, which has no seed mapping.
                alias = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "railway_engine",
                        "seed",
                        "import",
                        "--manifest",
                        str(args.manifest),
                    ],
                    env=env,
                    check=False,
                )
                print("Plan future seed alias exit: " + str(alias.returncode))
    finally:
        shutil.rmtree(root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
