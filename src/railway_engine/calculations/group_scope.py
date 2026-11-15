"""Classify trusted, frozen membership proofs without inventing an intersection.

Source producers must verify expected IDs against the pinned catalogue definition
and observed IDs against member lineage before passing a GroupProof. This module
cannot turn a model assertion, live catalogue lookup or weight into that proof.
"""

from decimal import Decimal, localcontext
from typing import Literal, TypedDict


class GroupProof(TypedDict):
    origin: Literal["published_group", "computed_group"]
    published_series_id: str | None
    definition_id: str
    expected_member_ids: dict[str, list[str]]
    observed_member_ids: dict[str, list[str]]


def _unsupported(reason):
    return {"scope": "unsupported", "members": [], "coverage": {}, "label": reason}


def _members(value):
    if (not isinstance(value, list) or not value or len(value) > 256
            or any(not isinstance(m, str) or not m or len(m) > 120 for m in value)
            or len(set(value)) != len(value)):
        return None
    return set(value)


def classify_group(proof: GroupProof | None, periods):
    """Return scope, named members, per-period coverage and server wording.

    No proof or incompatible endpoints are unsupported. The 2/3 count floor
    controls explicitly partial display only; it never establishes whole scope.
    """
    keys = {"origin", "published_series_id", "definition_id", "expected_member_ids", "observed_member_ids"}
    periods = list(periods)
    if (not isinstance(proof, dict) or set(proof) != keys or not periods
            or any(not isinstance(p, str) or not p for p in periods)
            or not isinstance(proof["definition_id"], str) or not proof["definition_id"]
            or proof["origin"] not in ("published_group", "computed_group")
            or not isinstance(proof["expected_member_ids"], dict)
            or not isinstance(proof["observed_member_ids"], dict)):
        return _unsupported("Frozen catalogue membership proof required.")
    published = proof["origin"] == "published_group"
    series_id = proof["published_series_id"]
    if published:
        if not isinstance(series_id, str) or not series_id or len(series_id) > 120:
            return _unsupported("Published group series identity required.")
        if not proof["expected_member_ids"] and not proof["observed_member_ids"]:
            return {"scope": "whole", "members": [], "coverage": {},
                    "label": "Published group series: " + series_id}
    elif series_id is not None:
        return _unsupported("Computed membership cannot assert a published series.")
    coverage, expected_sets, observed_sets = {}, [], []
    for period in periods:
        expected = _members(proof["expected_member_ids"].get(period))
        observed = _members(proof["observed_member_ids"].get(period))
        if expected is None or observed is None or not observed <= expected:
            return _unsupported("Missing or invalid frozen membership.")
        expected_sets.append(expected)
        observed_sets.append(observed)
        with localcontext() as context:
            context.prec = 28
            fraction = format(Decimal(len(observed)) / Decimal(len(expected)), "f")
        coverage[period] = {"observed": len(observed), "expected": len(expected), "fraction": fraction,
                            "missing_members": sorted(expected - observed), "floor": "2/3"}
    if any(s != expected_sets[0] for s in expected_sets) or any(s != observed_sets[0] for s in observed_sets):
        return _unsupported("Endpoints require the same expected and reporting members; no rematching.")
    observed, expected = observed_sets[0], expected_sets[0]
    if len(observed) * 3 < len(expected) * 2:
        return {"scope": "unsupported", "members": sorted(observed), "coverage": coverage,
                "label": "Partial total is below the two-thirds display floor."}
    scope = "whole" if observed == expected else "matched"
    members = sorted(observed)
    prefix = "Published group" if published and scope == "whole" else "Complete group" if scope == "whole" else "Matched reporting set"
    label = f"{prefix} ({len(observed)}/{len(expected)} members): " + ", ".join(members)
    if len(label) > 2000:
        return _unsupported("Named reporting set exceeds the display bound.")
    return {"scope": scope, "members": members, "coverage": coverage, "label": label}
