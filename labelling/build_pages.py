"""Compile issued review bundles into portable, offline HTML pages."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODES = ("cases", "answers", "pairs", "pages")


def canonical_hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _without_hash(value: dict) -> dict:
    return {key: content for key, content in value.items() if key != "sha256"}


def _verify(bundle: dict) -> None:
    if bundle.get("schema_version") != "railway-review-bundle-v1":
        raise ValueError("Unsupported review bundle version")
    if bundle.get("sha256") != canonical_hash(_without_hash(bundle)):
        raise ValueError("Bundle hash mismatch")
    if not bundle.get("assignee_role") or not bundle.get("items"):
        raise ValueError("A bundle needs an assignment and at least one item")
    ids = set()
    for item in bundle["items"]:
        if not item.get("item_id") or item["item_id"] in ids:
            raise ValueError("Missing or duplicate item ID")
        ids.add(item["item_id"])
        if item.get("payload_sha256") != canonical_hash(item["payload"]):
            raise ValueError("Item payload hash mismatch")


def _blind_copy(value):
    # Remove rather than hide: none of this data reaches the portable document.
    forbidden = {"proposal", "proposals", "prelabel", "pre_label", "score", "scores", "confidence", "model", "model_id", "model_family", "model_identity", "proposer", "proposer_id", "reader", "reader_id", "reader_name", "system_name", "blocking_reason"}
    if isinstance(value, dict):
        return {key: _blind_copy(content) for key, content in value.items() if key.lower() not in forbidden}
    if isinstance(value, list):
        return [_blind_copy(content) for content in value]
    return value


def _script_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False).replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def build_page(bundle: dict, output: str | Path, *, mode: str, blind: bool = False) -> Path:
    """Verify an issued bundle and compile it without fetching any resource.

    Blind projection keeps the issued bundle identity for return intake, while
    its own display hash covers the sanitized items actually given to a person.
    """
    if mode not in MODES:
        raise ValueError("Unsupported labelling mode")
    _verify(bundle)
    display = copy.deepcopy(bundle)
    for item in display["items"]:
        if blind or item.get("blind"):
            sanitized = _blind_copy(item)
            sanitized["blind"] = True
            sanitized["payload_sha256"] = canonical_hash(sanitized["payload"])
            item.clear()
            item.update(sanitized)
    display["sha256"] = canonical_hash(_without_hash(display))
    data = {"bundle": display, "issued_sha256": bundle["sha256"], "mode": mode}
    shell = (ROOT / "templates/shell.html").read_text()
    shell = shell.replace("/* INLINE_STYLE */", (ROOT / "templates/style.css").read_text())
    shell = shell.replace("/* INLINE_APP */", (ROOT / "templates/app.js").read_text())
    shell = shell.replace("BUNDLE_JSON", _script_json(data))
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(shell, encoding="utf-8")
    return target


def _demo_bundle(mode: str) -> dict:
    """Explicit synthetic UI example, never generated gold or course evidence."""
    payload = {"question": f"Synthetic {mode} example — practice only", "evidence": [{"id": "SYNTHETIC", "text": "Practice source text; no course facts."}]}
    annotation = {}
    label = "yes"
    kind = "match.contract_implements_project"
    if mode == "cases":
        kind = "eval.golden_case"
        annotation = {"intent": "document_question", "answer_type": "explained", "reference_answer": "Synthetic practice answer"}
    elif mode == "answers":
        kind = "judge.answer"
        payload["answer"] = "Synthetic candidate answer."
        payload["claims"] = [{"id": "claim-1", "text": "Synthetic claim"}]
    elif mode == "pages":
        kind = "parse.page_gold"
        payload.update(page_no=1, image_data="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jWZkAAAAASUVORK5CYII=")
        annotation = {"blocks": [], "numbers": [], "dates": [], "cells": [], "chart_readings": []}
        label = "confirmed"
    item = {"item_id": f"SYNTHETIC-{mode}", "kind": kind, "blind": False, "payload": payload, "payload_sha256": canonical_hash(payload), "proposal": {"label": label, "annotation": annotation}}
    bundle = {"schema_version": "railway-review-bundle-v1", "bundle_id": f"synthetic-{mode}", "assignee_role": "labeller-1", "created_utc": "2026-11-15T00:00:00Z", "items": [item]}
    bundle["sha256"] = canonical_hash(bundle)
    return bundle


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["build-pages"])
    parser.add_argument("--bundle", type=Path, help="Issued JSON bundle; omitted builds synthetic practice pages")
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--blind", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.bundle:
            if not args.mode:
                parser.error("--mode is required with --bundle")
            bundle = json.loads(args.bundle.read_text())
            name = re.sub(r"[^A-Za-z0-9_-]", "_", bundle.get("bundle_id", "bundle"))
            targets = [(bundle, args.mode, args.out / f"{name}-{args.mode}.html")]
        else:
            targets = [(_demo_bundle(mode), mode, args.out / f"synthetic-{mode}.html") for mode in ([args.mode] if args.mode else MODES)]
        for bundle, mode, target in targets:
            print(build_page(bundle, target, mode=mode, blind=args.blind))
    except (ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Cannot build pages: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
