"""Independent document reader measurement; never automatic promotion."""

from .runner import compare
from .retrieval import score_retrieval

__all__ = ["compare", "score_retrieval"]
