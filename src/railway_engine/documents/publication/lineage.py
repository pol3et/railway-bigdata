"""Explicit producer recipes. No missing inputs are inferred from current files."""

import hashlib
from pathlib import Path

from railway_engine.storage.manifests import canonical_bytes, validate_manifest


def config_digest(previous, input_manifest_sha):
    return hashlib.sha256(
        canonical_bytes(
            {"config_digest": previous, "input_manifest_sha": input_manifest_sha}
        )
    ).hexdigest()


def input_manifest(
    inputs,
    *,
    processor_key,
    processor_version,
    code_path,
    settings,
    pages,
    models,
    parents,
):
    body = dict(
        version=1,
        inputs=inputs,
        parent_manifests=sorted(set(parents)),
        recipe=dict(
            processor_key=processor_key,
            processor_version=processor_version,
            code_sha256=hashlib.sha256(Path(code_path).read_bytes()).hexdigest(),
            models=models,
            pages=sorted(set(pages)),
            settings=settings,
        ),
    )
    return validate_manifest("input_manifest", body)


def input_entry(sha, role, version, member_path=None):
    return dict(sha256=sha, role=role, version=version, member_path=member_path)


def require_inputs(body, required):
    validate_manifest("input_manifest", body)
    actual = {(v["sha256"], v["role"]) for v in body["inputs"]}
    if not set(required) <= actual:
        raise ValueError("Input manifest omits used dependencies")


def parse_inputs(draft, images, context, *, settings, code_path):
    entries = [
        input_entry(draft["document_key"], "data", "sha256:" + draft["document_key"])
    ]
    for page in images["pages"]:
        for key in ("image_sha_thumb", "image_sha_view"):
            entry = input_entry(page[key], "page_image", images["renderer_version"])
            if entry not in entries:
                entries.append(entry)
    for page in draft["pages"]:
        if page.get("ocr"):
            entry = input_entry(
                page["ocr"]["words_artifact_sha256"], "attachment", "ocr-words/1"
            )
            if entry not in entries:
                entries.append(entry)
    return input_manifest(
        entries,
        processor_key=context["processor_key"],
        processor_version=context["processor_version"],
        code_path=code_path,
        settings=settings,
        pages=[p["page_no"] for p in draft["pages"]],
        models=[
            dict(name=p["reader"], revision=p["reader_version"])
            for p in draft["parse"]["reader_plan"]
        ],
        parents=[],
    )


def register_capture_inputs(
    connection,
    storage,
    *,
    source_id,
    sha,
    processor_key,
    processor_version,
    settings,
    code_path,
    extras=(),
    run_id=None,
):
    """A caller's exact captured data and explicitly named auxiliary inputs."""
    from railway_engine.storage.manifests import ManifestStore

    entries = [input_entry(sha, "data", "sha256:" + sha), *extras]
    body = input_manifest(
        entries,
        processor_key=processor_key,
        processor_version=processor_version,
        code_path=code_path,
        settings=settings,
        pages=[],
        models=[],
        parents=[],
    )
    return ManifestStore(connection, storage).put(
        "input_manifest", body, source_id=source_id, run_id=run_id
    )
