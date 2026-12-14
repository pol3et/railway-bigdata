"""Real subprocess CLI acceptance with disposable deployment-role logins."""

import json
import os
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

from db.tests.K.helpers import actor, publish_sources
from infra.containers.test_support import migrated_test_database

ROOT = Path(__file__).resolve().parents[3]


def test_cli_validate_accept_and_search_under_real_roles(tmp_path):
    with migrated_test_database(
        None,  # Real CLI uses the deployed manifest, including publication inputs.
        "postgresql://postgres@127.0.0.1:55454/postgres",
    ) as url:
        with psycopg.connect(url) as db:
            publish_sources(db, tmp_path)
            ctx = actor(db)

        def run(command, variable, role):
            result = subprocess.run(
                [sys.executable, "-m", "railway_engine", "catalogue", *command],
                cwd=ROOT,
                env=os.environ | {variable: make_conninfo(url, user=role)},
                capture_output=True,
                text=True,
                check=False,
            )
            assert result.returncode == 0, result.stderr
            print(
                "python -m railway_engine catalogue "
                + command[0]
                + "; role="
                + role
                + "; exit=0"
            )
            if command[0] == "validate":
                print(result.stdout.strip())
            return json.loads(result.stdout)

        flags = [item for name in ('actor_id', 'workspace_id', 'request_id', 'reason')
                 for item in ('--' + name.replace('_', '-'), ctx[name])]
        imported = run(['import-proposal', *flags], 'RAIL_MIGRATOR_DATABASE_URL', 'migrator')
        assert imported['imported_rows'] == 9
        assert run(['import-proposal', *flags], 'RAIL_MIGRATOR_DATABASE_URL', 'migrator') == imported
        from uuid import uuid4
        ctx['request_id'] = str(uuid4())
        validated = run(["validate"], "RAIL_ADMIN_RO_DATABASE_URL", "admin_ro")
        assert validated["validated_bindings"] == 13
        assert validated["accepted_bindings"] == 0
        result = run(
            [
                "accept",
                "--actor-id",
                ctx["actor_id"],
                "--workspace-id",
                ctx["workspace_id"],
                "--request-id",
                ctx["request_id"],
                "--reason",
                ctx["reason"],
            ],
            "RAIL_MIGRATOR_DATABASE_URL",
            "migrator",
        )
        assert result["accepted_bindings"] == 13
        assert (
            run(["validate"], "RAIL_ADMIN_RO_DATABASE_URL", "admin_ro")[
                "accepted_bindings"
            ]
            == 13
        )
        search = run(
            ["search", "passenger traffic Hungary"],
            "RAIL_EVIDENCE_DATABASE_URL",
            "rail_catalog_reader",
        )
        assert search["entries"][0]["metric_id"] == "rail.passenger_km"
        annual = next(
            b
            for b in search["entries"][0]["bindings"]
            if b["binding_id"] == "eurostat.rail_pa_total.mio_pkm"
        )
        # Current captured source resumes in 2024; 2015-2023 remain suppressed.
        assert annual["coverage"]["by_geo"]["HU"]["last_observed"] == "2025"
        assert annual["coverage"]["by_geo"]["HU"]["gap_count"] == 9
