"""Conservative numeric qualification shared by normalization and evaluation."""

import hashlib
import json
from pathlib import Path

REGISTRY = Path(__file__).resolve().parents[4] / "contracts/numeric-flags.json"
ACCEPTED = {"accepted", "accepted_with_flags"}
VERIFIED = {"text_layer_verified", "native_verified"}


def policy_digest():
    return hashlib.sha256(REGISTRY.read_bytes()).hexdigest()


def critical_flags(flags, *, year_provenance=None):
    if not isinstance(flags, (list, tuple)) or any(
        not isinstance(f, str) for f in flags
    ):
        return ["flags_unknown"]
    registry = json.loads(REGISTRY.read_text())
    allowed = set(registry["informational"])
    if year_provenance in registry["conditional"]["year_not_applicable"]:
        allowed.add("year_not_applicable")
    return sorted(set(flags) - allowed)


def verdict_eligible(strength, page_status, retention, *, flags):
    return (
        strength in VERIFIED
        and page_status in ACCEPTED
        and retention == "original_bytes"
        and not critical_flags(flags)
    )


def numeric_quality(cell, page_status, retention):
    critical = critical_flags(
        cell.get("flags"), year_provenance=cell.get("year_provenance")
    )
    strength = cell.get("strength", "text_layer_unchecked")
    verified = bool(
        cell.get("value_num") is not None
        and strength in VERIFIED
        and page_status in ACCEPTED
        and not critical
    )
    return {
        "verified_numeric": verified,
        "verdict_eligible": verified and retention == "original_bytes",
        "effective_strength": "text_layer_unchecked"
        if strength in VERIFIED and not verified
        else strength,
        "critical_flags": critical,
    }


def whole_visible_word(word, geometry):
    """A clipped word is not evidence for all of its original characters."""
    left, bottom, right, top = geometry.plumber_crop
    return (
        left <= word["x0"]
        and word["x1"] <= right
        and geometry.media_height - top <= word["top"]
        and word["bottom"] <= geometry.media_height - bottom
    )
