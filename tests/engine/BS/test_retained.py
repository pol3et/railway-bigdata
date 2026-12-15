"""Retained inputs are checked before any database mutation."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest


def retained():
    assert importlib.util.find_spec("railway_engine.bootstrap"), (
        "Tracked bootstrap package is missing"
    )
    from railway_engine.bootstrap import retained

    return retained


def test_packaged_manifest_has_eight_originals_and_no_historical_ids():
    module = retained()
    manifest = module.default_manifest()
    assert manifest["schema_version"] == 1
    assert len(manifest["captures"]) == 8
    assert set(manifest["datasets"]) == {"rail_pa_total", "rail_pa_quartal", "sza0016", "rail_go_total"}
    assert all("fetch_id" not in row for row in manifest["captures"])
    assert ".ship" not in json.dumps(manifest)
    assert all(
        row["role"] in ("data", "structure", "catalogue")
        for row in manifest["captures"]
    )


@pytest.mark.parametrize(
    "damage", ["empty", "hash", "traversal", "duplicate", "mapping",
               "recipe_duplicate", "recipe_hash", "recipe_scale"]
)
def test_invalid_manifest_refuses_before_database_or_bytes(tmp_path, damage):
    module = retained()
    manifest = copy.deepcopy(module.default_manifest())
    if damage == "empty":
        manifest["captures"] = []
    if damage == "hash":
        manifest["captures"][0]["sha256"] = "a" * 63
    if damage == "traversal":
        manifest["captures"][0]["sha256"] = "../../outside"
    if damage == "duplicate":
        manifest["captures"][1]["item_key"] = manifest["captures"][0]["item_key"]
    if damage == "mapping":
        manifest["datasets"]["rail_pa_total"]["data"] = "unknown"
    if damage == 'recipe_duplicate':
        manifest['statistics_imports'] *= 2
    if damage == 'recipe_hash':
        manifest['statistics_imports'][0]['captures'][1]['sha256'] = 'a' * 64
    if damage == 'recipe_scale':
        manifest['statistics_imports'][0]['profile']['unit_multipliers']['KM'] = '1'
    with pytest.raises(ValueError):
        module.load_retained(
            None,
            None,
            raw_root=tmp_path,
            mount_marker=tmp_path / "absent",
            manifest=manifest,
        )


def test_missing_mount_and_missing_bytes_publish_nothing(tmp_path):
    module = retained()
    manifest = module.default_manifest()
    with pytest.raises((OSError, RuntimeError)):
        module.load_retained(
            None,
            None,
            raw_root=tmp_path,
            mount_marker=tmp_path / "absent",
            manifest=manifest,
        )
    marker = tmp_path / "README.md"
    marker.write_text("test drive")
    with pytest.raises((OSError, RuntimeError)):
        module.load_retained(
            None, None, raw_root=tmp_path, mount_marker=marker, manifest=manifest
        )


@pytest.fixture(scope="module")
def database():
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        yield url


def test_real_import_retry_and_concurrency(database):
    module = retained()
    import os
    import psycopg
    from concurrent.futures import ThreadPoolExecutor

    raw = Path(
        os.environ.get(
            "RAIL_BS_RAW_ROOT", str(Path.home() / "railway-data/raw")
        )
    )
    marker = Path(
        os.environ.get("RAIL_EXTERNAL_DRIVE_MARKER", str(Path.home() / "railway-data/README.md"))
    )

    def load():
        with (
            psycopg.connect(database, autocommit=True) as admin,
            psycopg.connect(database, autocommit=True) as acq,
        ):
            acq.execute("SET ROLE acq_writer")
            return module.load_retained(
                admin,
                acq,
                raw_root=raw,
                mount_marker=marker,
                manifest=module.default_manifest(),
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(lambda _: load(), range(2)))
    assert first["reading_ids"] == second["reading_ids"]
    assert first["counts"]["observations"] == 10203
    assert first["counts"]["series"] == 228
    with psycopg.connect(database) as db:
        from railway_engine.storage import Storage
        from railway_engine.storage.manifests import ManifestStore

        for code, result in first["datasets"].items():
            pin = db.execute(
                "SELECT input_manifest_sha FROM core.reading WHERE id=%s",
                (result["reading_id"],),
            ).fetchone()[0]
            body = db.execute(
                "SELECT body FROM raw.manifest WHERE sha256=%s", (pin,)
            ).fetchone()[0]
            if code in ('rail_if_line_tr', 'sza0030'):
                assert body['recipe']['settings']['profile']['dataset'] == code
                assert body['recipe']['settings']['profile']['unit_multipliers']['KM'] == '1000'
                ManifestStore(db, Storage(raw, db, mount_marker=marker)).verify(pin)
                continue
            expected = module.default_manifest()["datasets"][code]
            inputs = {v["item_key"]: v for v in module.default_manifest()["captures"]}
            actual = {(v["sha256"], v["role"]) for v in body["inputs"]}
            assert (inputs[expected["data"]]["sha256"], "data") in actual
            for kind in ("structure", "catalogue"):
                if expected[kind] is not None:
                    assert (inputs[expected[kind]]["sha256"], "structure") in actual
            assert any(v["role"] == "attachment" for v in body["inputs"])
            ManifestStore(db, Storage(raw, db, mount_marker=marker)).verify(pin)
        assert (
            db.execute(
                "SELECT count(*) FROM raw.fetch WHERE capture_kind='local_import'"
            ).fetchone()[0]
            == 11
        )
        assert (
            db.execute(
                "SELECT count(*) FROM ops.admin_action WHERE action='catalogue.accept'"
            ).fetchone()[0]
            == 1
        )
        assert (
            db.execute(
                "SELECT count(*) FROM raw.fetch WHERE captured_at < now()-interval '1 hour'"
            ).fetchone()[0]
            == 0
        )


def test_superuser_publication_refused(database):
    module = retained()
    import os
    import psycopg

    with psycopg.connect(database, autocommit=True) as db:
        with pytest.raises(ValueError, match="acq_writer"):
            module.load_retained(
                db,
                db,
                raw_root=Path(
                    os.environ.get(
                        "RAIL_BS_RAW_ROOT",
                        str(Path.home() / "railway-data/raw"),
                    )
                ),
                mount_marker=Path(
                    os.environ.get(
                        "RAIL_EXTERNAL_DRIVE_MARKER", str(Path.home() / "railway-data/README.md")
                    )
                ),
                manifest=module.default_manifest(),
            )


def test_acceptance_retry_identity_tracks_the_reviewed_vocabulary():
    from uuid import uuid4
    module=retained()
    workspace=str(uuid4())
    old={'tables': {'term': [{'term': 'Austria'}]}}
    new=copy.deepcopy(old);new['tables']['term'].append({'term': 'Germany'})
    first=module.acceptance_request_id(workspace,'a'*64,old)
    assert first==module.acceptance_request_id(workspace,'a'*64,copy.deepcopy(old))
    assert first!=module.acceptance_request_id(workspace,'a'*64,new)
