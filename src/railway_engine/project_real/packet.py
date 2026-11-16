"""Export an issued blind bundle without editing it or manufacturing a return."""
import json
from pathlib import Path
from uuid import uuid4
from labelling.build_pages import build_page
from railway_engine.review import Review, canonical
from .selection import BLOCKED, PrerequisiteMissing


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name+'.'+uuid4().hex+'.partial')
    try:
        temporary.write_text(canonical(value)+'\n')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def export_bundle(bundle, *, out, assignee, evidence, assets, require_document=True):
    """Resume rendering from the same issued identity after an interrupted export.

    The generic text-only option supports other source types in conformance tests.
    The authentic project packet requires registered evidence and page rasters.
    """
    Review.verify_bundle(bundle)
    if bundle['mode'] != 'blind' or bundle['pool'] != 'dev' or bundle['assignee'] != assignee:
        raise ValueError('Blind development bundle and exact assignment required')
    ids = {e for item in bundle['items'] for e in item['payload']['data'].get('evidence_ids', [])}
    if require_document:
        if not ids or not ids <= set(evidence):
            raise ValueError('Missing registered evidence attachments')
        for eid in ids:
            resolution = evidence[eid]
            viewer = resolution['viewer_payload']
            if (resolution['retention'] != 'original_bytes' or resolution['display'] != 'full'
                    or viewer['kind'] != 'document' or not viewer['image_sha_view']
                    or viewer['image_sha_view'] not in assets):
                raise ValueError('Missing retained full-page evidence raster')
    out = Path(out)
    if not out.is_absolute():
        raise ValueError('Absolute packet path required')
    out.mkdir(parents=True, exist_ok=True)
    target = out/'bundle.json'
    if target.exists():
        previous = json.loads(target.read_text())
        Review.verify_bundle(previous)
        if previous != bundle:
            raise ValueError('Packet belongs to a different issued bundle')
    else:
        atomic_json(target, bundle)
    temporary = out/('review.'+uuid4().hex+'.partial.html')
    try:
        build_page(bundle, temporary, mode='pairs', blind=True, reviewer_id=assignee,
                   evidence=evidence, assets=assets)
        temporary.replace(out/'review.html')
    finally:
        temporary.unlink(missing_ok=True)
    receipt = dict(schema_version=1, bundle_path=str(target), bundle_sha256=bundle['bundle_sha256'],
                   html_path=str(out/'review.html'))
    atomic_json(out/'packet.json', receipt)
    return receipt


def packet(selection, identity, claims, *, review, writer, storage, out):
    # Real issuance waits for the repaired project proposal input closure and
    # registered original-page attachments; export_bundle needs an issued bundle.
    raise PrerequisiteMissing(BLOCKED)
