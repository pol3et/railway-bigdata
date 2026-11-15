"""Bind blind human returns to the exact saved page payload, never to a proposal."""

from copy import deepcopy
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
from uuid import uuid4, UUID

from labelling.build_pages import canonical_hash, build_page, validate, _verify


def load_json(path, limit=20_000_000):
    path = Path(path)
    if path.stat().st_size > limit:
        raise ValueError("JSON input limit")
    return json.loads(path.read_text())


def intake(bundle, returned, pages, *, existing=None):
    _verify(bundle, "pages")
    validate("label-return", returned)
    if bundle["mode"] != "blind" or any("prelabel" in i for i in bundle["items"]):
        raise ValueError("qualification requires an unexposed blind assignment")
    if (
        returned["conflicts"]
        or returned["bundle_sha256"] != bundle["bundle_sha256"]
        or returned["labeller"] != bundle["assignee"]
    ):
        raise ValueError("return identity or conflict")
    items = {i["item_id"]: i for i in bundle["items"]}
    confirmed, labels = [], {}
    for session in returned["sessions"]:
        if (
            session["kind"] != "pages"
            or session["input_sha256"] != bundle["bundle_sha256"]
        ):
            raise ValueError("return session identity")
        for row in session["labels"]:
            key = row["item_id"]
            if key not in items or key in labels:
                raise ValueError("unknown or duplicate item")
            item = items[key]
            if (
                not row["blind"]
                or row["revision"] < item["revision"]
                or row["label"] not in item["label_space"]
            ):
                raise ValueError("stale revision or exposed truth")
            if key not in pages:
                raise ValueError("corrected payload required")
            page = pages[key]
            validate("page-gold", page)
            if row.get("annotation_sha256") != canonical_hash(page):
                raise ValueError("annotation hash mismatch")
            for field in (
                "page_id",
                "artifact_sha256",
                "page_no",
                "image_sha_view",
                "language",
                "page_kind",
            ):
                if page[field] != item["payload"]["data"][field]:
                    raise ValueError("page identity mismatch")
            if page["revision"] != row["revision"]:
                raise ValueError("annotation revision mismatch")
            labels[key] = deepcopy(row)
            if row["confirmation"] == "unsure" or row["label"] == "unsure":
                continue
            if (
                not row["human_confirmed"]
                or not page["human_confirmed"]
                or page["confirmed_by"] != bundle["assignee"]
                or not page["confirmed_at"]
            ):
                raise ValueError("independent human confirmation required")
            UUID(page["confirmed_by"])
            if any(
                c["value_num"] is not None
                and not {"row_header", "col_header", "year", "year_required"}
                <= c.keys()
                for c in page["cells"]
            ):
                raise ValueError("numeric association labels required")
            confirmed.append(deepcopy(page))
    result = dict(
        bundle_sha256=bundle["bundle_sha256"],
        return_sha256=canonical_hash(returned),
        confirmed_pages=confirmed,
        labelled=len(confirmed),
        target=len(items),
        labels=labels,
        exposures=[
            dict(
                kind="human_blind_return",
                return_sha256=canonical_hash(returned),
                at=returned["exported_utc"],
            )
        ],
    )
    if existing:
        if existing["bundle_sha256"] != result["bundle_sha256"]:
            raise ValueError("assignment changed")
        if existing["return_sha256"] == result["return_sha256"]:
            return existing
        for key, row in labels.items():
            prior = existing["labels"].get(key)
            if prior and (
                row["revision"] < prior["revision"]
                or row["revision"] == prior["revision"]
                and row != prior
            ):
                raise ValueError("changed duplicate or stale revision")
        result["exposures"] = existing["exposures"] + result["exposures"]
        result["labels"] = existing["labels"] | labels
        updated_ids = {items[k]["payload"]["data"]["page_id"] for k in labels}
        result["confirmed_pages"] = [
            p for p in existing["confirmed_pages"] if p["page_id"] not in updated_ids
        ] + confirmed
        result["labelled"] = len(result["confirmed_pages"])
    return result


def bundle(selection, assignee, out, *, review=None):
    """Selection contains registered PageGold identities and source-image paths."""
    UUID(assignee)
    issued = dict(
        schema_version="railway-review-bundle-v1",
        assignee_role="reviewer",
        audit_fraction="0.05",
        minimum_audit_items=1,
    )
    template = dict(item_kind="parse.page_gold")
    issued.update(
        bundle_id=str(uuid4()),
        created_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        mode="blind",
        assignee=assignee,
        pool="dev",
        items=[],
    )
    assets = {}
    for entry in selection["pages"]:
        page = deepcopy(entry["gold"])
        page.update(
            regions=[],
            cells=[],
            reading_order=[],
            human_confirmed=False,
            confirmed_by=None,
            confirmed_at=None,
            pool="dev",
        )
        validate("page-gold", page)
        image_path = Path(entry["image_path"])
        if image_path.stat().st_size > 100_000_000:
            raise ValueError("image limit")
        data = image_path.read_bytes()
        if hashlib.sha256(data).hexdigest() != page["image_sha_view"]:
            raise ValueError("image hash mismatch")
        assets[page["image_sha_view"]] = data
        item = deepcopy(template)
        item.pop("prelabel", None)
        item.update(
            item_id=str(uuid4()),
            revision=page["revision"],
            payload={"kind": "pages", "data": page},
            label_space=["confirmed", "unsure"],
        )
        item["payload_sha256"] = canonical_hash(item["payload"])
        issued["items"].append(item)
    if review is not None:
        item_ids = [
            review.create_item(
                "parse.page_gold",
                item["payload"],
                subject_refs={
                    "artifact_sha256": item["payload"]["data"]["artifact_sha256"]
                },
            )
            for item in issued["items"]
        ]
        issued = review.bundle(item_ids, assignee=assignee, mode="blind", pool="dev")
    else:
        issued.pop("bundle_sha256", None)
        issued["bundle_sha256"] = canonical_hash(issued)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    build_page(
        issued,
        out / "pages.html",
        mode="pages",
        blind=True,
        assets=assets,
        reviewer_id=assignee,
    )
    (out / "assignment.json").write_text(
        json.dumps(issued, indent=2, ensure_ascii=False) + "\n"
    )
    (out / "selection.json").write_text(
        json.dumps(selection, indent=2, ensure_ascii=False) + "\n"
    )
    (out / "exposures.json").write_text(
        json.dumps(
            [
                dict(
                    kind="blind_assignment",
                    at=datetime.now(UTC).isoformat(),
                    bundle_sha256=issued["bundle_sha256"],
                )
            ],
            indent=2,
        )
        + "\n"
    )
    return issued
