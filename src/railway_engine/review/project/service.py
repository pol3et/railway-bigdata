"""Prepare immutable proposals and verify recorded human decisions."""

import json
import os
from io import BytesIO
from uuid import UUID, NAMESPACE_URL, uuid5
from psycopg.types.json import Jsonb
from railway_engine.db.time import CanonicalWriter
from railway_engine.review import canonical, digest

KINDS = {
    "about": "match.passage_about_project",
    "funds": "match.funding_funds_project",
    "has_contract": "match.contract_implements_project",
}


def load_spec(data):
    if len(data) > 1024 * 1024:
        raise ValueError("Project spec exceeds 1 MiB")

    def pairs(entries):
        result = {}
        for k, v in entries:
            if k in result:
                raise ValueError("Duplicate JSON key")
            result[k] = v
        return result

    def constant(value):
        raise ValueError("Nonfinite JSON constant")

    s = json.loads(data, object_pairs_hook=pairs, parse_constant=constant)
    from railway_engine.calculations.contracts import validator
    from jsonschema import ValidationError

    try:
        validator("schema/project-audit.schema.json").validate(s)
    except ValidationError as exc:
        raise ValueError("Invalid project proposal shape") from exc
    if not isinstance(s, dict) or set(s) != {"project_id", "assignee", "relations"}:
        raise ValueError("Invalid project spec keys")
    for key in ("project_id", "assignee"):
        if not isinstance(s[key], str) or str(UUID(s[key])) != s[key]:
            raise ValueError("Canonical UUID required")
    if not isinstance(s["relations"], list) or not 1 <= len(s["relations"]) <= 256:
        raise ValueError("Expected 1..256 relations")
    seen = set()
    for r in s["relations"]:
        if (
            not isinstance(r, dict)
            or set(r) != {"subject_id", "predicate", "object_id", "evidence_ids"}
            or r["predicate"] not in KINDS
        ):
            raise ValueError("Invalid relation")
        for key in ("subject_id", "object_id"):
            if not isinstance(r[key], str) or str(UUID(r[key])) != r[key]:
                raise ValueError("Canonical UUID required")
        if r["subject_id"] == r["object_id"] or s["project_id"] not in (
            r["subject_id"],
            r["object_id"],
        ):
            raise ValueError("Relation must touch the selected project")
        if r["predicate"] in ("about", "funds") and r["object_id"] != s["project_id"]:
            raise ValueError("about/funds must point to project")
        ev = r["evidence_ids"]
        if (
            not isinstance(ev, list)
            or not 1 <= len(ev) <= 256
            or len(set(ev)) != len(ev)
        ):
            raise ValueError("Distinct source evidence required")
        for e in ev:
            if not isinstance(e, str) or str(UUID(e)) != e:
                raise ValueError("Canonical UUID required")
        key = (r["subject_id"], r["predicate"], r["object_id"])
        if key in seen:
            raise ValueError("Duplicate relation")
        seen.add(key)
    return s


def publish_candidates(writer, spec, *, storage=None):
    spec = load_spec(canonical(spec).encode())
    relations = sorted(
        (r | {"evidence_ids": sorted(r["evidence_ids"])} for r in spec["relations"]),
        key=canonical,
    )
    from railway_engine.storage import Storage
    from railway_engine.storage.manifests import ManifestStore, canonical_bytes
    from railway_engine.documents.publication.lineage import (
        input_manifest,
        input_entry,
        config_digest,
    )

    db = writer.connection
    storage = storage or Storage(os.environ["RAIL_RAW_ROOT"], db)
    manifests = ManifestStore(db, storage)
    db.execute("SELECT raw.manifest_write_lock()")
    ids = []
    # Stable relation order serializes overlapping batches; each relation has one
    # publication identity even when it appears in different proposal specs.
    for relation in relations:
        single = spec | {"relations": [relation]}
        factual = {"project_id": spec["project_id"], "relations": [relation]}
        logical = digest(factual)
        config = logical
        state = db.execute(
            "SELECT review.project_proposal_inputs(%s,%s)", (Jsonb(single), config)
        ).fetchone()[0]
        source = state["source_id"]
        proposal = storage.put(
            BytesIO(canonical_bytes(factual)),
            dict(
                source_id=source,
                run_id=None,
                artifact_class="upload",
                durability="original",
                retention_class="original",
                media_type="application/json",
            ),
        )["sha256"]
        body = input_manifest(
            [input_entry(proposal, "data", "sha256:" + proposal)]
            + [
                input_entry(sha, "attachment", "sha256:" + sha)
                for sha in sorted(state["evidence_artifacts"])
            ],
            processor_key="review.project_links@1",
            processor_version="1",
            code_path=__file__,
            settings=factual,
            pages=[],
            models=[],
            parents=state["parent_manifests"],
        )
        pin = manifests.put("input_manifest", body, source_id=source, run_id=None)
        config = config_digest(logical, pin)
        state = db.execute(
            "SELECT review.project_proposal_inputs(%s,%s)", (Jsonb(single), config)
        ).fetchone()[0]
        if state["published"]:
            ids.extend(state["assertion_ids"])
            continue
        rid = str(
            uuid5(NAMESPACE_URL, "railway:project-link:" + digest(relation) + ":" + pin)
        )
        reading = writer.start_reading(
            None, "review.project_links@1", "1", config, role="inference"
        )
        row = dict(
            id=rid,
            kind="assertion",
            lineage_key=rid,
            evidence_id=relation["evidence_ids"][0],
            data=dict(
                subject_id=relation["subject_id"],
                predicate=relation["predicate"],
                object_id=relation["object_id"],
                basis="inferred",
                method="human_review_candidate",
                method_ref=config,
            ),
        )
        writer.publish_reading(
            reading,
            dict(
                input_manifest_sha=pin,
                records=[row],
                assertion_evidence=[
                    dict(assertion_id=rid, evidence_id=e, role="supports")
                    for e in relation["evidence_ids"]
                ],
            ),
        )
        ids.append(rid)
    return sorted(ids)


def prepare(review, spec, writer=None):
    spec = load_spec(canonical(spec).encode())
    writer = writer or CanonicalWriter(review.db)
    with writer.connection.transaction():
        ids = publish_candidates(writer, spec)
    with review.db.transaction():
        items = [review.request_review(rid) for rid in ids]
        bundle = review.bundle(
            items, assignee=spec["assignee"], mode="blind", pool="dev"
        )
    return dict(project_id=spec["project_id"], assertion_ids=ids, bundle=bundle)


def verify(review, bundle):
    review.verify_bundle(bundle)
    links = review.db.execute(
        "SELECT review.project_accepted_bundle(%s,%s,%s)",
        (bundle["bundle_sha256"], review.actor_id, review.workspace_id),
    ).fetchone()[0]
    if len(links) != len(bundle["items"]):
        raise ValueError(
            "Every proposed link must have a confirmed accepted human decision"
        )
    return dict(bundle_sha256=bundle["bundle_sha256"], links=links)
