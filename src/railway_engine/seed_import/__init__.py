"""Verified frozen development import; originals win over legacy check values."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from .readers import (
    csv_rows,
    decimal,
    exact_json,
    jsonstat,
    ods_cells,
    sheet_value,
    xlsx_cells,
    xpath_value,
)

FROZEN_SHA256 = "1ece67aef418540c665e1eb13adb942768041156e91ccdb5007c9d695b94d75f"
MAX_INPUT = 20_000_000
RELATIONS = (
    ("oebb-announcement", "tested_by", "orf-opening"),
    ("ridership-forecast", "compared_with", "oebb-ridership"),
    ("ridership-forecast", "conditional_on", "semmering-condition"),
    ("ted-contract-before", "modified_to", "ted-contract-after"),
)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def read_file(path):
    if path.stat().st_size > MAX_INPUT:
        raise ValueError("oversized import input")
    return path.read_bytes()


def verify_manifest(path, *, expected_sha=FROZEN_SHA256):
    return _verified_seed(read_file(Path(path)), expected_sha)


def _verified_seed(data, expected_sha):
    if sha256(data) != expected_sha:
        raise ValueError("manifest hash mismatch")
    seed = exact_json(data)
    if seed.get("version") != 1:
        raise ValueError("unsupported manifest version")
    ids = [r["id"] for r in seed["records"]]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate legacy id")
    sources = [s["id"] for s in seed["sources"]]
    if len(set(sources)) != len(sources) or any(
        r["source_id"] not in sources for r in seed["records"]
    ):
        raise ValueError("invalid source references")
    return seed


@dataclass
class PreparedImport:
    manifest_sha: str
    seed: dict
    artifacts: dict
    sources: list
    observations: list
    money: list
    documents: list
    relations: list
    accounting: list


def prepare(path, *, expected_sha=FROZEN_SHA256):
    path = Path(path).resolve(strict=True)
    manifest_bytes = read_file(path)
    seed = _verified_seed(manifest_bytes, expected_sha)
    artifacts = {
        expected_sha: {
            "bytes": manifest_bytes,
            "source_key": "legacy-seed",
            "media_type": "application/json",
            "artifact_class": "legacy_export",
            "durability": "unique_derived",
        }
    }
    sources, observations, money, documents, accounting = [], [], [], [], []
    # Validate every declared path before opening any source, even in custom fixtures.
    for source in seed["sources"]:
        if "file" in source:
            target = path.parent / source["file"]
            if (
                Path(source["file"]).is_absolute()
                or ".." in Path(source["file"]).parts
                or not target.resolve().is_relative_to(path.parent)
            ):
                raise ValueError("source path escapes frozen root")
    for source in seed["sources"]:
        source = dict(source)
        rows = [
            (i, r)
            for i, r in enumerate(seed["records"])
            if r["source_id"] == source["id"]
        ]
        source["basis"] = (
            "inherited_unverified"
            if source["retention"]
            in {
                "derived_rows_frozen_original_unavailable",
                "research_transcription_only_original_unavailable",
            }
            else "inherited"
        )
        source["captured_at"] = (
            source.get("original_retrieved_at")
            or next(
                (
                    r.get("original_retrieved_at")
                    for _, r in rows
                    if r.get("original_retrieved_at")
                ),
                None,
            )
            or seed["frozen_at"] + "T00:00:00+00:00"
        )
        if source.get("published_at"):
            published = source["published_at"]
            source["publisher_released_precision"] = (
                "month" if len(published) == 7 else "day"
            )
            source["publisher_released_at"] = (
                published + ("-01" if len(published) == 7 else "") + "T00:00:00+00:00"
            )
        if "file" in source:
            data = read_file(path.parent / source["file"])
            if sha256(data) != source["sha256"]:
                raise ValueError("source hash mismatch: " + source["id"])
            source["artifact_sha"] = source["sha256"]
            suffix = Path(source["file"]).suffix
            media = {
                ".json": "application/json",
                ".csv": "text/csv",
                ".xml": "application/xml",
                ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                ".ods": "application/vnd.oasis.opendocument.spreadsheet",
            }[suffix]
            artifacts.setdefault(
                source["sha256"],
                {
                    "bytes": data,
                    "source_key": source["id"],
                    "media_type": media,
                    "artifact_class": "legacy_export"
                    if suffix == ".csv"
                    else "publisher_response",
                    "durability": "unique_derived" if suffix == ".csv" else "original",
                },
            )
        else:
            data, suffix = manifest_bytes, ""
            source["artifact_sha"] = expected_sha
        sources.append(source)
        base = {
            "source_key": source["id"],
            "publisher": source["publisher"],
            "artifact_sha": source["artifact_sha"],
            "basis": source["basis"],
            "pointer_resolved": True,
        }
        if suffix == ".json":
            normalized = list(jsonstat(data))
            lookup = {r["selector"]["pointer"]: r for r in normalized}
            for row in normalized:
                dims = row["dimensions"]
                row.update(base, legacy_ids=[], unit=dims["unit"], metric=source["id"])
                observations.append(row)
            for _, old in rows:
                new = lookup[old["locator"]]
                if new["dimensions"] != old["dimensions"]:
                    raise ValueError("legacy JSON-stat coordinates disagree")
                new["legacy_ids"].append(old["id"])
                new["metric"] = old["metric"]
                changed = new["value"] != decimal(old["value"])
                accounting.append(
                    {
                        "legacy_id": old["id"],
                        "action": "replaced" if changed else "re-read",
                        "reason": "held JSON-stat cell; complete stored response decoded",
                        "source_key": source["id"],
                        "value_changed": changed,
                        "seed_value": str(old["value"]),
                        "source_value": str(new["value"]),
                        "artifact_sha": source["artifact_sha"],
                        "selector": new["selector"],
                        "known_from_basis": source["basis"],
                    }
                )
        elif suffix in {".xlsx", ".ods", ".csv", ".xml"}:
            sheets = (
                xlsx_cells(data)
                if suffix == ".xlsx"
                else ods_cells(data)
                if suffix == ".ods"
                else None
            )
            csv = csv_rows(data) if suffix == ".csv" else None
            for _, old in rows:
                if suffix == ".csv":
                    held, selector = csv[old["id"]]
                    if (
                        held["dataset"] != source["id"]
                        or held["country_code"] != old["country"]
                        or str(old["year"]) != held["observation_year"]
                    ):
                        raise ValueError("derived CSV identity mismatch")
                    raw, value = held["value"], decimal(held["value"])
                elif suffix == ".xml":
                    value, raw, selector = xpath_value(data, old["locator"])
                else:
                    value, raw, selector = sheet_value(sheets, old["locator"])
                new = dict(
                    base,
                    value=value,
                    value_raw=raw,
                    selector=selector,
                    legacy_ids=[old["id"]],
                    metric=old["metric"],
                    dimensions=dict(
                        old.get("dimensions", {}),
                        freq="A",
                        geo=old["country"],
                        metric=old["metric"],
                    ),
                    period=str(old["year"]),
                    unit=old["unit"],
                    flags=list(old.get("flags") or ""),
                    missing_reason=None,
                )
                if suffix == ".xml":
                    new.update(
                        balance_role="before"
                        if old["metric"] == "contract_before"
                        else "after",
                        currency="EUR",
                    )
                    money.append(new)
                else:
                    observations.append(new)
                changed = value != decimal(old["value"])
                accounting.append(
                    {
                        "legacy_id": old["id"],
                        "action": "replaced" if changed else "re-read",
                        "reason": "held derived CSV, originals unavailable"
                        if suffix == ".csv"
                        else "held original cell",
                        "source_key": source["id"],
                        "value_changed": changed,
                        "seed_value": str(old["value"]),
                        "source_value": str(new["value"]),
                        "artifact_sha": source["artifact_sha"],
                        "selector": new["selector"],
                        "known_from_basis": source["basis"],
                    }
                )
        else:
            for index, old in rows:
                documents.append(
                    dict(
                        base,
                        old=old,
                        legacy_ids=[old["id"]],
                        selector={
                            "selector_type": "json_pointer",
                            "pointer": f"/records/{index}/passage",
                        },
                    )
                )
                accounting.append(
                    {
                        "legacy_id": old["id"],
                        "action": "imported",
                        "reason": "research transcription only"
                        if source["basis"] == "inherited_unverified"
                        else "frozen excerpt only; full edition unavailable",
                        "source_key": source["id"],
                        "value_changed": False,
                        "artifact_sha": source["artifact_sha"],
                        "selector": documents[-1]["selector"],
                        "known_from_basis": source["basis"],
                    }
                )
    ids = {r["legacy_id"] for r in accounting}
    relations = [
        {
            "subject": s,
            "legacy_predicate": p,
            "object": o,
            "method": "legacy_rule",
            "score": None,
            "decision": None,
        }
        for s, p, o in RELATIONS
        if s in ids and o in ids
    ]
    if ids != {r["id"] for r in seed["records"]} or len(accounting) != len(ids):
        raise ValueError("incomplete legacy accounting")
    return PreparedImport(
        expected_sha,
        seed,
        artifacts,
        sources,
        observations,
        money,
        documents,
        relations,
        accounting,
    )


from .publication import import_seed

__all__ = [
    "FROZEN_SHA256",
    "import_seed",
    "prepare",
    "verify_handoff",
    "verify_manifest",
]


def verify_handoff(path, expected_sha):
    """The larger historical CSV is archival bytes only, never canonical rows."""
    data = read_file(Path(path))
    if sha256(data) != expected_sha:
        raise ValueError("handoff hash mismatch")
    return {"bytes": data, "sha256": expected_sha}
