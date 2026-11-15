"""Document search and exact passage reads behind the frozen F port."""

from .chunks import chunk_passages
from .projection import SearchError, project_hit, project_passage
from .ranking import FusionGuard, reciprocal_rank_fusion
from .service import SearchService

__all__ = [
    "FusionGuard",
    "SearchError",
    "SearchService",
    "chunk_passages",
    "project_hit",
    "project_passage",
    "reciprocal_rank_fusion",
]
