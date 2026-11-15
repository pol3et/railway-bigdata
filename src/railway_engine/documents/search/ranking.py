"""Rank fusion is ordering, never evidence verification."""

from dataclasses import dataclass
from fractions import Fraction


def reciprocal_rank_fusion(keyword, vector):
    scores = {}
    for leg in (keyword, vector):
        for rank, key in enumerate(list(dict.fromkeys(leg))[:50], 1):
            scores[key] = scores.get(key, Fraction()) + Fraction(1, 60 + rank)
    return sorted(scores, key=lambda key: (-scores[key], key))


@dataclass(frozen=True)
class FusionGuard:
    identifier_only: bool = False

    @classmethod
    def from_measurements(cls, *, keyword_engine, vector_found, merged_found, total):
        if (
            keyword_engine not in {"bm25", "builtin"}
            or any(
                type(n) is not int or not 0 <= n <= total
                for n in (vector_found, merged_found)
            )
            or type(total) is not int
            or total < 1
        ):
            raise ValueError("invalid retrieval measurements")
        return cls(keyword_engine == "builtin" and merged_found < vector_found)

    def keyword_candidates(self, language_candidates, identifier_candidates):
        return list(
            dict.fromkeys(
                identifier_candidates
                if self.identifier_only
                else [*language_candidates, *identifier_candidates]
            )
        )[:50]
