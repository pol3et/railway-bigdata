from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tests.engine.SV.conftest import retained, sql_call, target_for


def resolve(db, c, t):
    return sql_call(
        db,
        "stream_source_target",
        c,
        *(
            t[k]
            for k in ("run_id", "evidence_id", "edition_id", "reading_id", "fetch_id")
        ),
    )


def test_target_is_scoped_and_pinned(retained):
    t = target_for(retained)
    with psycopg.connect(retained.api_url, autocommit=True) as db:
        result = resolve(db, retained.context, t)
        assert result["capture"]["artifact_sha"] == t["artifact_sha"]
        assert result["display"] == "full"
        assert result["retention"] == "original_bytes"
        assert result["artifact"]["sha256"] == t["artifact_sha"]
        assert result["capture"]["fetch_id"] == t["fetch_id"]
        for key in ("run_id", "evidence_id", "edition_id", "reading_id", "fetch_id"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                resolve(db, retained.context, t | {key: str(uuid4())})
        for key in ("workspace_id", "user_id"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                resolve(db, retained.context | {key: str(uuid4())}, t)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("SELECT * FROM raw.artifact")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("SELECT * FROM raw.evidence")
    with psycopg.connect(retained.reader_url, autocommit=True) as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            resolve(db, retained.context, t)


def test_resolver_keeps_saved_fetch_after_repeat_capture(retained):
    t = target_for(retained)
    with retained.db.transaction(force_rollback=True):
        retained.db.execute(
            """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
            SELECT source_id,request_key,requested_uri,request,trigger,capture_kind,'unchanged',artifact_sha FROM raw.fetch WHERE id=%s""",
            (t["fetch_id"],),
        )
        result = resolve(retained.db, retained.context, t)
        assert result["capture"]["reading_id"] == t["reading_id"]
        assert result["capture"]["fetch_id"] == t["fetch_id"]


def test_saved_capture_survives_publication_return_and_corrected_reading(retained):
    from io import BytesIO
    from railway_engine.acquisition.stats import parse_bytes, publish_batch
    from railway_engine.storage import Storage

    f = retained
    cap = next(
        c
        for c in f.captures
        if c["title"] == "rail_pa_total" and c["selector"]["row_ordinal"] > 0
    )
    t = target_for(f, cap)
    before = resolve(f.db, f.context, t)
    original = (f.root / "raw" / Storage.key(t["artifact_sha"])).read_bytes()
    # Synthetic change to the public miniature fixture only; no real retained file changes.
    import csv, io
    from decimal import Decimal

    rows = list(csv.reader(io.StringIO(original.decode("utf-8-sig"))))
    index = rows[0].index("OBS_VALUE")
    changed = False
    for row in rows[1:]:
        if row[index].replace(".", "", 1).isdigit():
            row[index] = str(Decimal(row[index]) + 1)
            changed = True
            break
    assert changed
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerows(rows)
    other = out.getvalue().encode()
    source = before["artifact"]["source_id"]
    store = Storage(f.root / "raw", f.db, mount_marker=f.root / "README.md")
    from railway_engine.documents.publication.lineage import register_capture_inputs
    from railway_engine.acquisition.stats.parser import VERSION

    def pin(batch):
        return register_capture_inputs(
            f.db,
            store,
            source_id=source,
            sha=batch.artifact_sha,
            processor_key="acq.stats_parse@1",
            processor_version=VERSION,
            code_path=__file__,
            settings=dict(
                fixture="SV synthetic correction",
                dataset=batch.dataset,
                config_digest=batch.config_digest,
            ),
        )

    with f.db.transaction(force_rollback=True):
        for data, outcome in ((other, "new_bytes"), (original, "unchanged")):
            artifact = store.put(
                BytesIO(data),
                dict(
                    source_id=source,
                    artifact_class="publisher_response",
                    durability="original",
                    retention_class="original",
                    run_id=None,
                    media_type="text/csv",
                ),
            )
            fetch = f.db.execute(
                """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
                VALUES (%s,'rail_pa_total','https://example.test/synthetic-history','{}','manual','http',%s,%s) RETURNING id""",
                (source, outcome, artifact["sha256"]),
            ).fetchone()[0]
            batch = parse_bytes(data, "rail_pa_total")
            publish_batch(
                f.db,
                batch,
                source_id=source,
                fetch_id=fetch,
                input_manifest_sha=pin(batch),
            )
            assert resolve(f.db, f.context, t) == before
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                f.db.transaction(),
            ):
                resolve(f.db, f.context, t | {"fetch_id": str(fetch)})
        from railway_engine.acquisition.stats.registry import get_profile, Profile, decode
        from railway_engine.acquisition.stats.binding import input_body
        from railway_engine.acquisition.stats.recipes import Recipe
        from railway_engine.storage.manifests import ManifestStore
        from tests.engine.A.test_recipes import package
        config = get_profile('rail_pa_total').config
        config.update(population_note='Synthetic corrected population', metadata_hashes=[])
        config['decoder'] = dict(family='tabular', wire_version='csv', version='1')
        profile = Profile.from_config(config)
        corrected = decode(original, {}, profile)
        recipe_config = package()['recipe']
        recipe_config.update(dataset='rail_pa_total', profile_digest=profile.full_digest,
                             completeness=config['completeness'])
        recipe_config['source']['source_id'] = source
        recipe_config['requests'][0].update(item_key='rail_pa_total:data', url='https://example.test/synthetic-history')
        recipe = Recipe.from_config(recipe_config, profile)
        body = input_body(recipe, profile, {'rail_pa_total:data': {'sha256': corrected.artifact_sha}})
        corrected_pin = ManifestStore(f.db, store).put('input_manifest', body, source_id=source, run_id=None)
        publication = publish_batch(
            f.db,
            corrected,
            source_id=source,
            fetch_id=t['fetch_id'],
            input_manifest_sha=corrected_pin,
            profile=profile,
        )
        assert publication["reading_id"] != t["reading_id"]
        assert resolve(f.db, f.context, t) == before
        with pytest.raises(psycopg.errors.InsufficientPrivilege), f.db.transaction():
            resolve(f.db, f.context, t | {"reading_id": publication["reading_id"]})


def test_source_resolver_installed_by_registered_migration(retained):
    applied = {
        row[0]
        for row in retained.db.execute("SELECT file FROM rail_migrations.applied")
    }
    assert "0034a_source_target.sql" in applied
    assert retained.db.execute(
        "SELECT to_regprocedure('conv.stream_source_target(jsonb,uuid,uuid,uuid,uuid,uuid)') IS NOT NULL"
    ).fetchone()[0]
