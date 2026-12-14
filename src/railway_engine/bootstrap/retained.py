"""Verify every retained input before publishing through the acquisition role."""

import hashlib
from io import BytesIO
import json
import os
from importlib.resources import files
from pathlib import Path
from uuid import UUID, uuid5

from jsonschema import validate, ValidationError
from psycopg.types.json import Jsonb

from railway_engine.acquisition.stats.parser import (
    parse_bytes,
    read_toc,
    structure_codes,
    reconcile,
)
from railway_engine.acquisition.stats.service import (
    prepare_sources,
    register_processor,
    publish_batch,
    source_specs,
)
from railway_engine.catalogue.reference import accept_reference, reference_config
from railway_engine.acquisition.stats.intake import import_manifest, _retained_bytes, _decode
from railway_engine.acquisition.stats.recipes import validate_package
from railway_engine.storage import Storage


def default_manifest():
    return json.loads(files(__package__).joinpath("demo-captures.json").read_text())


def acceptance_request_id(workspace_id, manifest_sha, reference):
    digest = hashlib.sha256(json.dumps(reference, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return str(uuid5(UUID(workspace_id), 'retained-demo-accept/'+manifest_sha+'/'+digest))


def validate_manifest(manifest):
    try:
        validate(
            manifest,
            json.loads(files(__package__).joinpath("manifest.schema.json").read_text()),
        )
    except ValidationError:
        raise ValueError('Invalid retained capture manifest') from None
    inputs = {item['item_key']: item for item in manifest['captures']}
    from railway_engine.acquisition.stats.adapter import StatisticsAdapter
    expected = {}
    for spec in source_specs():
        for ref in StatisticsAdapter(spec['source_id']).discover(None, spec, None):
            kind = ref['item_key'].split(':')[1]
            expected[ref['item_key']] = 'catalogue' if kind == 'toc' else kind
    if len(inputs) != len(expected) or set(inputs) != set(expected):
        raise ValueError('Distinct retained inputs for every configured dataset are required')
    sources = {s['source_key']: s['source_id'] for s in source_specs()}
    for key, item in inputs.items():
        source = sources[
            "ksh-statistics" if key.startswith("sza0016:") else "eurostat-statistics"
        ]
        if item["role"] != expected[key] or item["source_id"] != source:
            raise ValueError("Retained input role/source mismatch")
    for code, mapping in manifest["datasets"].items():
        if mapping != {
            "data": code + ":data",
            "structure": None if code == "sza0016" else code + ":structure",
            "catalogue": None if code == "sza0016" else "eurostat:toc",
        }:
            raise ValueError("Retained input mapping mismatch")
    datasets = set(manifest['datasets'])
    for package in manifest.get('statistics_imports', []):
        recipe, _, _ = validate_package(package)
        code = recipe.config['dataset']
        if code in datasets:
            raise ValueError('Duplicate retained dataset import')
        datasets.add(code)
    return inputs


def verified_inputs(raw_root, mount_marker, manifest):
    inputs = validate_manifest(manifest)
    store = Storage(raw_root, None, mount_marker=mount_marker)
    payloads = {}
    for key, item in inputs.items():
        sha = item["sha256"]
        # Storage's directory walker refuses symlinks and traversal at every level.
        with store._directory(Storage.key(sha).split("/")[:-1]) as parent:
            fd = os.open(
                sha, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
            )
            with os.fdopen(fd, "rb") as stream:
                store._verify(stream, sha, item["byte_count"])
                payloads[key] = stream.read()
    batches = {code: parse_bytes(payloads[mapping['data']], code) for code, mapping in manifest['datasets'].items()}
    toc = read_toc(payloads['eurostat:toc'])
    for code, mapping in manifest['datasets'].items():
        if mapping['structure'] is None:
            continue
        if not structure_codes(payloads[code+':structure'], code) or not reconcile(batches[code], toc[code]['values'])['matches']:
            raise ValueError('Retained statistics do not reconcile')
    # Explicit profiles have their own immutable recipe/metadata pins. Verify and
    # decode every one before either database connection can mutate anything.
    for package in manifest.get('statistics_imports', []):
        recipe, profile, captures = validate_package(package)
        _decode(recipe, profile, captures, _retained_bytes(store, captures))
    return inputs, batches


def load_retained(
    admin_db, acq_db, *, raw_root: Path, mount_marker: Path, manifest: dict
) -> dict:
    inputs, batches = verified_inputs(raw_root, mount_marker, manifest)
    if acq_db.execute("SELECT current_user").fetchone()[0] != "acq_writer":
        raise ValueError("Retained publication requires acq_writer")
    manifest_sha = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    # Session lock spans the two role connections, including acceptance. Publication
    # itself is a single transaction; a crash before acceptance is safe to retry.
    lock = "retained-import:" + manifest_sha
    admin_db.execute("SELECT pg_advisory_lock(hashtextextended(%s,0))", (lock,))
    try:
        with admin_db.transaction():
            prepare_sources(admin_db)
            register_processor(admin_db)
            actor = admin_db.execute(
                "SELECT id FROM app.user_account WHERE display_name='Project owner' AND platform_role='admin' AND status='active'"
            ).fetchone()
            workspace = admin_db.execute(
                "SELECT id FROM app.workspace WHERE slug='team'"
            ).fetchone()
            if not actor or not workspace:
                raise ValueError("Bootstrap requires migrated demo identity")
        result = {
            "workspace_id": str(workspace[0]),
            "actor_id": str(actor[0]),
            "manifest_sha256": manifest_sha,
            "network_calls": 0,
            "datasets": {},
        }
        with acq_db.transaction():
            from railway_engine.documents.publication.lineage import (
                register_capture_inputs,
                input_entry,
            )
            from railway_engine.acquisition.stats.parser import VERSION

            acq_db.execute("SELECT raw.manifest_write_lock()")
            store = Storage(raw_root, acq_db, mount_marker=mount_marker)
            selection = store.put(
                BytesIO(
                    json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
                ),
                dict(
                    source_id=next(iter(inputs.values()))["source_id"],
                    run_id=None,
                    artifact_class="upload",
                    durability="original",
                    retention_class="original",
                    media_type="application/json",
                ),
            )["sha256"]
            fetches = {}
            for key, item in inputs.items():
                sha, source = item["sha256"], item["source_id"]
                acq_db.execute(
                    "SELECT raw.storage_register(%s)",
                    (
                        Jsonb(
                            dict(
                                sha256=sha,
                                storage_key=Storage.key(sha),
                                byte_count=item["byte_count"],
                                source_id=source,
                                artifact_class="publisher_response",
                                durability="original",
                                retention_class="original",
                                run_id=None,
                                media_type="text/csv"
                                if item["role"] == "data"
                                else "application/xml",
                            )
                        ),
                    ),
                )
                prior = acq_db.execute(
                    """SELECT id FROM raw.fetch WHERE source_id=%s AND request_key=%s
                    AND artifact_sha=%s AND capture_kind='local_import' AND request->>'manifest_sha256'=%s
                    ORDER BY captured_at,id LIMIT 1""",
                    (source, key, sha, manifest_sha),
                ).fetchone()
                if prior:
                    fetch = prior[0]
                else:
                    request = dict(
                        method="LOCAL_IMPORT",
                        original_url=item["url"],
                        original_params=item["params"],
                        original_batch=manifest["original_batch"],
                        manifest_sha256=manifest_sha,
                        recipe_revision=manifest["recipe_revision"],
                        input_role=item["role"],
                    )
                    fetch = acq_db.execute(
                        """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
                        VALUES(%s,%s,%s,%s,'legacy_capture','local_import','new_bytes',%s) RETURNING id""",
                        (source, key, item["url"], Jsonb(request), sha),
                    ).fetchone()[0]
                fetches[key] = (source, fetch)
            for code, batch in batches.items():
                source, fetch = fetches[code + ":data"]
                mapping = manifest["datasets"][code]
                extras = [input_entry(selection, "attachment", "sha256:" + selection)]
                for kind in ("structure", "catalogue"):
                    if mapping[kind] is not None:
                        sha = inputs[mapping[kind]]["sha256"]
                        extras.append(input_entry(sha, "structure", "sha256:" + sha))
                        if kind == "structure":
                            extras.append(input_entry(sha, "codes", "sha256:" + sha))
                pin = register_capture_inputs(
                    acq_db,
                    store,
                    source_id=source,
                    sha=batch.artifact_sha,
                    processor_key="acq.stats_parse@1",
                    processor_version=VERSION,
                    code_path=__file__,
                    settings=dict(
                        dataset=code,
                        config_digest=batch.config_digest,
                        retained_manifest_sha=manifest_sha,
                        recipe_revision=manifest["recipe_revision"],
                    ),
                    extras=extras,
                )
                result["datasets"][code] = publish_batch(
                    acq_db,
                    batch,
                    source_id=source,
                    fetch_id=fetch,
                    input_manifest_sha=pin,
                )
            for package in manifest.get('statistics_imports', []):
                code = package['recipe']['dataset']
                result['datasets'][code] = import_manifest(
                    acq_db, store, package,
                    actor_context=dict(user_id=result['actor_id'],
                                       workspace_id=result['workspace_id']),
                )
        with admin_db.transaction():
            accept_reference(
                admin_db,
                actor_id=result["actor_id"],
                workspace_id=result["workspace_id"],
                request_id=acceptance_request_id(
                    result["workspace_id"], manifest_sha, reference_config()
                ),
                reason="Accept verified retained statistics for local comparison",
            )
            result["counts"] = dict(
                admin_db.execute("""SELECT 'observations',count(*) FROM stats.observation
                UNION ALL SELECT 'series',count(*) FROM stats.series
                UNION ALL SELECT 'readings',count(*) FROM core.reading WHERE status='published'
                UNION ALL SELECT 'artifacts',count(*) FROM raw.artifact""").fetchall()
            )
        result["reading_ids"] = [
            result["datasets"][code]["reading_id"] for code in sorted(result['datasets'])
        ]
        return result
    finally:
        admin_db.execute("SELECT pg_advisory_unlock(hashtextextended(%s,0))", (lock,))
